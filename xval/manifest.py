"""The S6 result manifest (signoff item SO-7; rules R3, R5, R11, R12, R13): python -m xval manifest.

It lists EVERY execution logged under every policy version (complete, partial, exploratory, not_run, error,
invalid), checks the log (each record has its shard line with the same sha256, each line its record; each record
cites a registered policy file and the registration digest of its gate under that file; each record's commit
descends from the commit that added the policy file it cites, git merge-base --is-ancestor), and evaluates, for the
policy in force:
  gates     per gate the executions that count for its current registration (rule R13: records of any version
            under which the gate's registration, s6_policy.gate_registration, equals the one in force, with an
            intact log entry), the first complete run (R3), the recorded fixes and the run that decides after them,
            the latest execution and a status;
  coverage  per stage, the gates rule R5 forces (non-report-only gates of every case whose data_status is not
            to_be_imported, plus gates of a to_be_imported case that an all_of sign-off item names) and which of
            them lack a complete run, failed or are blocked; a stage is complete when all of them passed (R12);
  signoff   the S6a evaluation of every item SO-1..SO-8: met / not_met / blocked, with the gates (or checks) that
            decide it; a check record (SO-6) counts only when it ran under the policy in force, at a commit that
            descends from that policy's registration commit, on a tree with no uncommitted change outside the results
            tree (xval 1.3.1; 'fresh_dirty' on a dirty tree and 'unchecked' without git: never counted);
  scope     the statement SO-8 asks for, derived from the policy's gates that carry a `scope` key.

Private records (decision D6): the log of a private case lives in <results>/private/ (xval.store PRIVATE_CASES). The
manifest is built over both trees, then split: the public manifest (<results>/manifest.json) keeps, for an execution
or gate of a private case, only the gate id, outcome, flags and record sha256 (no metrics, no case-file hash, no paths
into private/), and the private supplement (<results>/private/manifest_private.json) holds the full entries.

Imported executions (decision D5): records of runs the harness did not make (record_kind imported_execution: a CI run
imported from its log, verifier recomputes outside the harness) are listed like every execution, with flags.imported;
an imported complete run can be a gate's first complete run, and the gate entry then carries its caveat.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .policy import helper
from .provenance import utc_now
from .store import PRIVATE_CASES, PRIVATE_DIR, Store, dumps

MANIFEST_SCHEMA = "ai4r-s6-xval-manifest"
MANIFEST_VERSION = 1
PUBLIC_FALLBACK_ITEMS = ("SO-3",)            # a gate under its fallback does not count (SO-3 text)
# listed only: invalid executions never count; a tree that changed while a gate ran is recorded in the record
INFORMATIONAL = ("commit_unchecked_invalid", "tree_changed_during_run")
DEVIATION_ITEMS = ("SO-5",)                  # an unresolved sample deviation blocks the item
PRIVATE_PREFIX = PRIVATE_DIR + "/"
PUBLIC_PRIVATE_EXEC_KEYS = ("gate_id", "outcome", "flags", "record_sha256")
# decision D7: the external env of the policy_v2 heat records (ai4r-ies-xval on gpu-host: TESPy 0.11.3, SolUtil 0.1.0,
# Solverz 0.11.1), which those records do not carry, as measured by the S6a-2b heat verifier
EXTERNAL_ENV_NOTES = [{
    "env": "ai4r-ies-xval", "host": "gpu-host", "measured_utc": "2026-10-29T17:54Z", "measured_by": "S6a-2b heat verifier",
    "conda_list_explicit_sha256": "4ed00211b2a7a7831e3d9e189188dd2c23c21aef7ddaab1abdbd23aff623e366",
    "conda_list_command": "~/anaconda3/bin/conda list -p ~/anaconda3/envs/ai4r-ies-xval --explicit | sha256sum",
    "pip_freeze_sha256": "8c8898a7f14dc631e66da0a5c0dc4e0f419b6b1a29ac2505a76bffff884f6e22",
    "pip_freeze_command": "~/anaconda3/envs/ai4r-ies-xval/bin/pip freeze | sha256sum",
    "applies_to": "the policy_v2 heat records of areas heat_barry, heat_barrysu, heat_ies134, heat_syn (S6a-2b run "
                  "2026-10-29T17:04-17:09Z) whose TESPy / SolUtil side ran in ai4r-ies-xval; conda-meta/history and "
                  "site-packages last changed 2026-10-26 15:56-15:58Z, before those runs",
    "evidence": "[R] design_claude_2026-10-25/experiments/s6_xval/s6a2b_result.json verifications[heat].defects (the "
                "full hashes are in the verifier's run output); from xval 1.2.0 on, every record carries the env "
                "identity of each external interpreter (codes.<code>.env_identity)"}]


def _time_key(x: dict) -> tuple:
    """Execution order: start time, else end time (an imported verifier recompute records only when its output was
    written), else the run date."""
    return (x.get("started_utc") or x.get("ended_utc") or x.get("run_date") or "", x.get("execution_id") or "")


def _metric_summary(rec: dict) -> dict:
    out = {}
    for q, ent in (rec.get("quantities") or {}).items():
        if not isinstance(ent, dict):
            continue
        if "max_abs_diff" in ent:
            out[q] = ent["max_abs_diff"]
        elif "equal" in ent:
            out[q] = {"equal": ent["equal"]}
        else:
            out[q] = ent.get("metric")
    return out


def build(h) -> dict:
    """The manifest for harness h (its results tree, policy directory and provenance)."""
    s6, store, prov, pols = h.s6, h.store, h.prov, h.policies
    cur = pols.current
    integrity = {k: [] for k in ("unparsable_records", "unparsable_lines", "records_without_shard_line",
                                 "shard_lines_without_record", "record_sha256_mismatch", "record_path_mismatch",
                                 "duplicate_execution_ids", "unknown_policy", "unknown_gate",
                                 "registration_digest_mismatch", "commit_not_descending", "commit_unchecked",
                                 "commit_unchecked_invalid", "tree_changed_during_run", "private_routing_mismatch",
                                 "files_without_record")}
    lines, line_files, line_tree = {}, {}, {}
    trees = ((store, ""), (h.private_store, PRIVATE_PREFIX)) if hasattr(h, "private_store") else ((store, ""),)
    for st, pre in trees:
        for f in st.shard_files():
            for ln in st.read_lines(f):
                if ln.get("_unparsable"):
                    integrity["unparsable_lines"].append(f"{pre}{f.name}:{ln['_line']}")
                    continue
                eid = ln.get("execution_id")
                if eid in lines:
                    integrity["duplicate_execution_ids"].append(eid)
                lines[eid], line_files[eid], line_tree[eid] = ln, pre + f.name, pre
    regcommits = {pf.sha256: prov.registration_commit(pf.rel) for pf in pols.files}
    same = {}

    def unchanged(pf, gid) -> bool:
        """Rule R13: the gate's registration under the cited file equals its registration in force (the comparison
        s6_policy.check_supersession makes)."""
        if gid not in cur.index or gid not in pf.index:
            return False
        key = (pf.sha256, gid)
        if key not in same:
            same[key] = pf is cur or s6.gate_registration(pf.doc, gid) == s6.gate_registration(cur.doc, gid)
        return same[key]
    execs, seen = [], set()
    for st, pre in trees:                       # records are listed by name (xval.store.is_record_name, xval 1.3.1):
        integrity["files_without_record"] += [pre + f for f in st.files_without_record()]   # nothing unaccounted for
    for st, pre, p in [(st, pre, p) for st, pre in trees for p in st.record_files()]:
        try:
            rec, sha = Store.load(p)
        except (OSError, ValueError) as e:
            integrity["unparsable_records"].append(f"{pre}{st.rel(p)}: {e}")
            continue
        eid, gid = rec.get("execution_id"), rec.get("gate_id")
        own = st.rel(p)                                   # relative to its own tree (what its shard line names)
        rel = pre + own
        private = bool(pre)
        ok = True
        if p.name != f"{eid}.json" or p.parent.name != gid:
            integrity["record_path_mismatch"].append(rel)
            ok = False
        if eid in seen:
            integrity["duplicate_execution_ids"].append(eid)
            ok = False
        seen.add(eid)
        ln = lines.get(eid)
        if ln is None:
            integrity["records_without_shard_line"].append(rel)
            ok = False
        elif ln.get("record_sha256") != sha or ln.get("record") != own or line_tree.get(eid) != pre:
            integrity["record_sha256_mismatch"].append(rel)
            ok = False
        case_id = (rec.get("case") or {}).get("case_id")
        if (case_id in PRIVATE_CASES) != private:
            integrity.setdefault("private_routing_mismatch", []).append(rel)
            ok = False
        cited = pols.by_sha((rec.get("policy") or {}).get("sha256"))
        if cited is None or cited.version != str((rec.get("policy") or {}).get("policy_version")):
            integrity["unknown_policy"].append(rel)
            ok = False
        elif gid not in cited.index:
            integrity["unknown_gate"].append(rel)
            ok = False
        elif cited.digest(gid) != (rec.get("registration") or {}).get("digest"):
            integrity["registration_digest_mismatch"].append(rel)
            ok = False
        if ((rec.get("repo_after") or {}).get("changed_during_run")):
            integrity["tree_changed_during_run"].append(rel)
        repo = rec.get("repo") or {}
        reg = regcommits.get(cited.sha256) if cited else None
        desc = prov.is_ancestor(reg, repo.get("commit")) if (reg and repo.get("commit")) else None
        if desc is False:
            integrity["commit_not_descending"].append(rel)
        elif desc is None:
            # an execution the harness already flagged invalid (e.g. no repository provenance) is listed but never
            # counts; it cannot block SO-7 by lacking the commit it was flagged for
            key = "commit_unchecked_invalid" if (rec.get("flags") or {}).get("invalid") else "commit_unchecked"
            integrity.setdefault(key, []).append(rel)
        env = rec.get("env") or {}
        fp = env.get("fingerprint") or {}
        case = rec.get("case") or {}
        dig = (rec.get("registration") or {}).get("digest")
        execs.append({
            "execution_id": eid, "gate_id": gid, "private": private, "case_id": case_id,
            "record_kind": rec.get("record_kind"), "area": rec.get("area"), "stage": rec.get("stage"),
            "tier": rec.get("tier"), "kind": rec.get("kind"), "label": (rec.get("label") or {}).get("text"),
            "label_key": (rec.get("label") or {}).get("key"), "report_only": rec.get("report_only"),
            "outcome": rec.get("outcome"), "flags": rec.get("flags"), "evidence_class": rec.get("evidence_class"),
            "metrics": _metric_summary(rec), "not_evaluated": rec.get("not_evaluated"),
            "partial_reasons": rec.get("partial_reasons"), "blocked_reason": rec.get("blocked_reason"),
            "fallback": rec.get("fallback"), "deviations": rec.get("deviations") or [],
            "source_hashes": {"case_file": case.get("file_sha256"),
                              "inputs": {i.get("path"): i.get("sha256") for i in rec.get("inputs") or []},
                              "shared_inputs": {k: v.get("sha256") for k, v in (rec.get("shared_inputs") or {}).items()}},
            "policy_version": (rec.get("policy") or {}).get("policy_version"),
            "policy_sha256": (rec.get("policy") or {}).get("sha256"), "registration_digest": dig,
            "counts_for_current": bool(ok and cited is not None and unchanged(cited, gid)),
            "repo_commit": repo.get("commit"), "repo_source": repo.get("source"), "repo_dirty": repo.get("dirty"),
            "diff_sha256": repo.get("diff_sha256"), "untracked_sha256": repo.get("untracked_sha256"),
            "registration_commit": reg, "commit_descends_from_registration": desc,
            "env": {"conda_env": env.get("conda_env"), "conda_list_explicit_sha256": env.get("conda_list_explicit_sha256"),
                    "env_hash": fp.get("sha256"), "matches_lock": fp.get("matches_lock")},
            "host": (rec.get("host") or {}).get("alias"), "started_utc": rec.get("started_utc"),
            "ended_utc": rec.get("ended_utc"), "run_date": rec.get("run_date"), "record": rel, "record_sha256": sha,
            "imported": (rec.get("import") or None), "integrity_ok": ok})
    for eid, ln in lines.items():
        if eid not in seen:
            integrity["shard_lines_without_record"].append(f"{line_files[eid]}: {eid}")
    execs.sort(key=_time_key)

    fixes = _side_records(store, "_fixes", "fixes.jsonl", integrity, pols, regcommits, prov)
    checks = _side_records(store, "_checks", "checks.jsonl", integrity, pols, regcommits, prov)

    gates, by_gate = {}, {}
    for x in execs:
        by_gate.setdefault(x["gate_id"], []).append(x)
    for gid, (case, g) in cur.index.items():
        gates[gid] = _gate_entry(gid, case, g, cur, pols, by_gate.get(gid, []), fixes, prov)
    dropped = {}
    for pf in pols.files[:-1]:
        for gid in pf.index:
            if gid not in cur.index:
                dropped.setdefault(gid, {"last_version": pf.version,
                                         "executions": [x["execution_id"] for x in by_gate.get(gid, [])]})
    coverage = {st: _coverage(cur, gates, st) for st in sorted((cur.doc.get("stages") or {}))}
    scope = _scope(cur)
    fresh = _check_freshness(cur, checks, regcommits.get(cur.sha256), prov)
    for c in checks:                                     # SO-6 freshness of each check record (xval 1.3.1)
        c["freshness"] = (fresh.get(c.get("execution_id")) or {}).get("freshness")
    signoff = _signoff_s6a(cur, gates, coverage.get("S6a", {}), integrity, execs, checks, scope, fresh=fresh)
    policies = []
    prev = None
    for pf in pols.files:
        try:
            cp = s6.check_policy(pf.doc)
        except Exception as e:  # noqa: BLE001 - reported, not fatal
            cp = [f"check_policy raised {e!r}"]
        try:
            cs = s6.check_supersession(prev.doc, pf.doc) if prev is not None else []
        except Exception as e:  # noqa: BLE001
            cs = [f"check_supersession raised {e!r}"]
        policies.append({"file": pf.rel, "policy_version": pf.version, "sha256": pf.sha256,
                         "sidecar_ok": pf.sidecar_ok, "status": pf.doc.get("status"),
                         "registration_commit": regcommits.get(pf.sha256), "check_policy": cp,
                         "check_supersession_with_previous": cs, "n_gates": len(pf.index)})
        prev = pf
    problems = {k: v for k, v in integrity.items() if v and k not in INFORMATIONAL}
    return {
        "manifest_schema": MANIFEST_SCHEMA, "manifest_version": MANIFEST_VERSION, "generated_utc": utc_now(),
        "generated_on": prov.host_state().get("alias"), "repo_head": prov.head(),
        "results_root": str(store.root), "policy_in_force": cur.cite(), "policies": policies,
        "summary": {"executions": len(execs), "gate_executions_counting_for_current": sum(
                    1 for x in execs if x["counts_for_current"]),
                    "by_outcome": _count(x["outcome"] for x in execs),
                    "by_policy_version": _count(x["policy_version"] for x in execs),
                    "integrity_ok": not problems, "fixes": len(fixes), "checks": len(checks),
                    "S6a_forced": coverage.get("S6a", {}).get("n_forced"),
                    "S6a_passed": len(coverage.get("S6a", {}).get("passed", [])),
                    "S6a_missing_complete_run": coverage.get("S6a", {}).get("missing_complete_run"),
                    "S6a_signoff": {k: v["status"] for k, v in signoff["items"].items()}},
        "integrity": integrity,
        "executions": execs, "fixes": fixes, "checks": checks,
        "gates": gates, "dropped_gates": dropped, "coverage": coverage, "scope_statement": scope,
        "signoff": {"S6a": signoff},
        "external_env_notes": EXTERNAL_ENV_NOTES,
        "notes": ["R11 descent is checked against the commit that added the policy file a record cites (each record "
                  "is judged under the version it cites, rule R2); commit_unchecked lists records whose descent git "
                  "could not decide here (no checkout, no commit). Fix and check records are held to it too (xval "
                  "1.3.1), by the commit at which they were written (a check's repo.commit, a fix's "
                  "head_at_recording).",
                  "SO-6 (xval 1.3.1): a check record counts only when it cites the policy in force, ran at a commit "
                  "descending from that policy's registration commit, and ran on a tree with no uncommitted change "
                  "outside the results tree (repo.dirty false; a stamped snapshot also tree_verified). Its freshness "
                  "is fresh, fresh_dirty, stale_policy, stale_commit or unchecked; only fresh counts.",
                  "R13: an execution counts for a gate of the policy in force when its registration digest equals the "
                  "gate's current one; executions of an earlier entry of a changed gate are listed under "
                  "earlier_entry_executions and never count."],
    }


def _count(it) -> dict:
    out = {}
    for k in it:
        out[str(k)] = out.get(str(k), 0) + 1
    return out


def _side_records(store, sub, line_file, integrity, pols=None, regcommits=None, prov=None) -> list:
    """The fix (_fixes) or check (_checks) records with their shard lines. With pols / regcommits / prov, each is also
    held to rule R11 as the execution records are (xval 1.3.1): the policy it cites must be a registered file
    (unknown_policy) and the commit at which it was written (a check: repo.commit; a fix: head_at_recording; a fix's
    own 'commit' is the fixed code's) must descend from that policy's registration commit (commit_not_descending;
    commit_unchecked when git cannot decide, commit_unchecked_invalid for a check whose provenance was invalid)."""
    lines = {ln.get("execution_id"): ln for ln in store.read_lines(store.root / line_file) if not ln.get("_unparsable")}
    out = []
    for p in store.record_files(sub):
        try:
            rec, sha = Store.load(p)
        except (OSError, ValueError) as e:
            integrity["unparsable_records"].append(f"{store.rel(p)}: {e}")
            continue
        ln = lines.pop(rec.get("execution_id"), None)
        if ln is None:
            integrity["records_without_shard_line"].append(store.rel(p))
        elif ln.get("record_sha256") != sha:
            integrity["record_sha256_mismatch"].append(store.rel(p))
        if pols is not None:
            pol = rec.get("policy") or {}
            cited = pols.by_sha(pol.get("sha256"))
            commit = (rec.get("repo") or {}).get("commit") if sub == "_checks" else rec.get("head_at_recording")
            if cited is None or cited.version != str(pol.get("policy_version")):
                integrity["unknown_policy"].append(store.rel(p))
            else:
                reg = (regcommits or {}).get(cited.sha256)
                desc = prov.is_ancestor(reg, commit) if (prov is not None and reg and commit) else None
                if desc is False:
                    integrity["commit_not_descending"].append(store.rel(p))
                elif desc is None:
                    integrity["commit_unchecked_invalid" if rec.get("invalid") else "commit_unchecked"].append(
                        store.rel(p))
        rec = dict(rec, record=store.rel(p), record_sha256=sha)
        out.append(rec)
    for eid in lines:
        integrity["shard_lines_without_record"].append(f"{line_file}: {eid}")
    out.sort(key=lambda r: (r.get("recorded_utc") or r.get("ended_utc") or "", r.get("execution_id")))
    return out


def _brief(x) -> dict | None:
    if x is None:
        return None
    out = {"execution_id": x["execution_id"], "outcome": x["outcome"], "policy_version": x["policy_version"],
           "started_utc": x["started_utc"], "repo_commit": x["repo_commit"], "record": x["record"],
           "record_sha256": x["record_sha256"]}
    if x.get("imported"):
        out["imported"] = True
        out["caveat"] = (x["imported"] or {}).get("caveat")
    return out


def _gate_entry(gid, case, g, cur, pols, xs, fixes, prov) -> dict:
    dig = cur.digest(gid)
    mine = [x for x in xs if x["counts_for_current"]]               # integrity ok and registration unchanged (R13)
    earlier = [x for x in xs if not x["counts_for_current"]]
    complete = [x for x in mine if (x["flags"] or {}).get("complete") and x["outcome"] in ("pass", "fail")
                and not (x["flags"] or {}).get("invalid")]
    first = complete[0] if complete else None
    my_fixes = [f for f in fixes if gid in (f.get("gate_ids") or [])]
    verdict_run, chain = first, ([first["execution_id"]] if first else [])
    for f in my_fixes:
        after = [x for x in complete if (x["started_utc"] or "") > (f.get("recorded_utc") or "")
                 and prov.is_ancestor(f.get("commit"), x["repo_commit"]) is True]
        if after and after[0]["execution_id"] not in chain:
            verdict_run = after[0]
            chain.append(after[0]["execution_id"])
    latest = mine[-1] if mine else None
    if verdict_run is not None:
        status = "passed" if verdict_run["outcome"] == "pass" else "failed"
    elif case["data_status"] == "to_be_imported":
        status = "to_be_imported"
    elif not mine:
        status = "never_run"
    elif latest["outcome"] == "not_run":
        status = "blocked"
    elif any(x["outcome"] in ("pass", "fail") for x in mine):
        status = "partial_only"
    else:
        status = "no_complete_run"
    s6 = helper()
    reg = s6.gate_registration(cur.doc, gid)
    carried = [pf.version for pf in pols.files if gid in pf.index and s6.gate_registration(pf.doc, gid) == reg]
    return {
        "stage": g.get("stage"), "tier": g.get("tier"), "kind": g.get("kind"), "label": g.get("label"),
        "report_only": bool(g.get("report_only")), "signoff_eligible": g.get("signoff_eligible", True),
        "case_id": case["case_id"], "data_status": case["data_status"], "public": case["public"],
        "registration_digest": dig, "registration_unchanged_in": carried,
        "executions": [x["execution_id"] for x in mine], "n_executions": len(mine),
        "earlier_entry_executions": [{"execution_id": x["execution_id"], "policy_version": x["policy_version"],
                                      "outcome": x["outcome"]} for x in earlier],
        "first_complete_run": _brief(first), "fixes": [{"fix_id": f["execution_id"], "commit": f.get("commit"),
                                                        "recorded_utc": f.get("recorded_utc"),
                                                        "reason": f.get("reason")} for f in my_fixes],
        "verdict_chain": chain, "verdict_run": _brief(verdict_run),
        "first_complete_run_caveat": None if first is None or not first.get("imported") else (
            "the first complete run is IMPORTED from evidence, not executed by the harness: "
            + str((first["imported"] or {}).get("caveat"))),
        "verdict": None if verdict_run is None else verdict_run["outcome"],
        "verdict_fallback": None if verdict_run is None else verdict_run.get("fallback"),
        "verdict_deviations": [] if verdict_run is None else verdict_run.get("deviations") or [],
        "latest": None if latest is None else dict(_brief(latest), flags=latest["flags"],
                                                     blocked_reason=latest.get("blocked_reason")),
        "status": status, "decides": not g.get("report_only"),
    }


def _forced_by_items(cur) -> set:
    out = set()
    for item in cur.doc["signoff"]["items"]:
        out |= set(item.get("all_of") or [])
    return out


def _coverage(cur, gates, stage) -> dict:
    all_of = _forced_by_items(cur)
    forced, not_forced = [], []
    for gid, (case, g) in cur.index.items():
        if g.get("stage") != stage:
            continue
        if g.get("report_only"):
            not_forced.append({"gate_id": gid, "why": "report_only (R4)"})
        elif case["data_status"] != "to_be_imported" or gid in all_of:
            forced.append(gid)
        else:
            not_forced.append({"gate_id": gid, "why": f"case {case['case_id']} is to_be_imported"})
    missing = [gid for gid in forced if gates[gid]["verdict"] is None]
    return {"forced": forced, "n_forced": len(forced),
            "passed": [gid for gid in forced if gates[gid]["verdict"] == "pass"],
            "failed": [gid for gid in forced if gates[gid]["verdict"] == "fail"],
            "missing_complete_run": missing,
            "missing_by_status": {gid: gates[gid]["status"] for gid in missing},
            "blocked": [gid for gid in forced if gates[gid]["status"] in ("blocked", "to_be_imported")],
            "not_forced": not_forced,
            "complete": bool(forced) and all(gates[gid]["verdict"] == "pass" for gid in forced)}


def _scope(cur) -> dict:
    scoped = [{"gate_id": gid, "scope": g["scope"], "report_only": bool(g.get("report_only")), "stage": g.get("stage"),
               "case_id": case["case_id"]} for gid, (case, g) in cur.index.items() if "scope" in g]
    optional = [s for s in scoped if s["scope"] == "optional_step9"]
    in_scope = any(not s["report_only"] for s in optional)
    names = ", ".join(s["gate_id"] for s in optional) or "no gate"
    return {"generic_coupling_in_scope": in_scope, "gates": scoped,
            "statement": (f"Generic coupling (critic step 9) is {'IN' if in_scope else 'NOT in'} the gated S6 scope: "
                          f"policy {cur.version} registers {names} as optional (scope optional_step9)"
                          f"{'' if in_scope else ' and report-only: it is recorded when run and never decides'}.")}


def _usable(gid, gates, item_id) -> bool:
    """A passing verdict that may satisfy a sign-off item: never a report-only gate (R4), a gate with
    signoff_eligible false (R12), or a verdict run under a registered fallback that counts as no tier (SO-3 text;
    fallback.counts_as_tier none)."""
    g = gates[gid]
    if g["report_only"] or g["signoff_eligible"] is False or g["verdict"] != "pass":
        return False
    fb = g["verdict_fallback"]
    if fb and (item_id in PUBLIC_FALLBACK_ITEMS or fb.get("counts_as_tier") in (None, "none")):
        return False
    return True


def _available(gid, gates, stage="S6a") -> bool:
    g = gates[gid]
    return g["stage"] == stage and g["data_status"] != "to_be_imported" and g["status"] != "blocked"


def _gate_item(gid, gates, item_id) -> dict:
    g = gates[gid]
    return {"gate_id": gid, "stage": g["stage"], "data_status": g["data_status"], "status": g["status"],
            "verdict": g["verdict"], "usable": _usable(gid, gates, item_id), "available_in_S6a": _available(gid, gates)}


def _tree_clean(repo: dict):
    """(clean, why) of a check record's repo state: no uncommitted change outside the results tree (repo.dirty False:
    an empty `git diff HEAD` and no untracked file, the results tree excluded) and, for a stamped snapshot, a tree that
    matched its stamp (tree_verified)."""
    dirty = repo.get("dirty")
    n_untracked = len(repo.get("untracked") or [])
    if dirty is not False:
        return False, (f"the tree that ran was not that commit (dirty={dirty!r}: diff sha256 "
                       f"{str(repo.get('diff_sha256'))[:12]}, {repo.get('diff_bytes')} bytes; {n_untracked} untracked "
                       "file(s) outside the results tree)")
    if repo.get("source") == "stamp" and repo.get("tree_verified") is not True:
        return False, "the snapshot did not match its stamp (tree_verified false)"
    return True, None


def _check_freshness(cur, checks, regcommit, prov) -> dict:
    """{check execution id: {'counts': bool, 'freshness': text, 'why': text}} of the sign-off check records (SO-6, xval
    1.3.1): a check counts for sign-off only when it ran under the policy in force (its cited sha256 and version), at a
    commit that is the registration commit of that policy or a descendant (git merge-base --is-ancestor), on a tree
    with no uncommitted change outside the results tree (_tree_clean): only then did it examine a committed tree.
    'fresh' counts; 'fresh_dirty' (policy and commit right, the tree dirty), 'stale_policy' (another policy version),
    'stale_commit' (a commit that does not descend from the registration commit) and 'unchecked' (git cannot decide
    here: no checkout, no registration commit or no commit in the record) do not."""
    out = {}
    for c in checks:
        pol = c.get("policy") or {}
        repo = c.get("repo") or {}
        commit = repo.get("commit")
        if pol.get("sha256") != cur.sha256 or str(pol.get("policy_version")) != cur.version:
            f = "stale_policy"
            why = f"ran under policy {pol.get('policy_version')} ({str(pol.get('sha256'))[:12]}), not {cur.version}"
        else:
            desc = prov.is_ancestor(regcommit, commit) if (regcommit and commit) else None
            if desc is True:
                clean, dirty_why = _tree_clean(repo)
                at = f"policy {cur.version} at {str(commit)[:12]}, which descends from its registration commit " \
                     f"{str(regcommit)[:12]}"
                f, why = ("fresh", at) if clean else ("fresh_dirty", f"{at}, but {dirty_why}: not counted")
            elif desc is False:
                f, why = "stale_commit", f"commit {str(commit)[:12]} does not descend from the registration commit " \
                                         f"{str(regcommit)[:12]} of policy {cur.version}"
            else:
                f, why = "unchecked", ("descent from the registration commit unchecked here (registration commit "
                                       f"{regcommit}, check commit {commit}; git unavailable or the commit unknown): "
                                       "not counted")
        out[c.get("execution_id")] = {"counts": f == "fresh", "freshness": f, "why": why}
    return out


def _signoff_s6a(cur, gates, cov_s6a, integrity, execs, checks, scope, fresh=None) -> dict:
    items = {}
    for item in cur.doc["signoff"]["items"]:
        iid = item["id"]
        if "any_of" in item or "all_of" in item:
            mode = "all_of" if "all_of" in item else "any_of"
            gl = [gid for gid in item[mode] if gid in gates]
            info = [_gate_item(gid, gates, iid) for gid in gl]
            usable = [i["gate_id"] for i in info if i["usable"]]
            failed = [i["gate_id"] for i in info if i["verdict"] == "fail"]
            unavailable = [i["gate_id"] for i in info if not i["available_in_S6a"] and not i["usable"]]
            pending = [i["gate_id"] for i in info if i["available_in_S6a"] and i["verdict"] is None]
            dev = [i["gate_id"] for i in info if iid in DEVIATION_ITEMS and gates[i["gate_id"]]["verdict_deviations"]]
            unusable = [i["gate_id"] for i in info if i["verdict"] == "pass" and not i["usable"]]
            if mode == "all_of":
                if failed:
                    st, why, deciding = "not_met", "failed: " + ", ".join(failed), failed
                elif dev:
                    st, why, deciding = "blocked", "unresolved sample deviation in " + ", ".join(dev), dev
                elif len(usable) == len(gl):
                    st, why, deciding = "met", "every gate passed", gl
                elif unavailable:
                    st, why, deciding = "blocked", ("not runnable in S6a (stage S6b, case to_be_imported or "
                                                    "blocked): " + ", ".join(unavailable)
                                                    + (f"; no passing complete run yet: {', '.join(pending)}"
                                                       if pending else "")), unavailable + pending
                elif pending:
                    st, why, deciding = "not_met", "no passing complete run yet: " + ", ".join(pending), pending
                else:
                    st, why, deciding = "not_met", ("passed but cannot satisfy the item (report-only, ineligible or "
                                                    "under a fallback): " + ", ".join(unusable)), unusable
            else:
                if usable:
                    st, why, deciding = "met", "passed: " + usable[0], usable[:1]
                elif pending:
                    st, why, deciding = "not_met", "no passing complete run yet: " + ", ".join(pending), pending
                elif unavailable:
                    st, why, deciding = "blocked", ("no candidate gate can satisfy it in S6a (stage S6b, case "
                                                    "to_be_imported or blocked): " + ", ".join(unavailable)
                                                    + (f"; failed: {', '.join(failed)}" if failed else "")
                                                    + (f"; passed but unusable: {', '.join(unusable)}" if unusable
                                                       else "")), unavailable
                else:
                    st, why, deciding = "not_met", ("every candidate failed or cannot satisfy it: "
                                                    + ", ".join(failed + unusable)), failed + unusable
            items[iid] = {"status": st, "mode": mode, "reason": why, "deciding": deciding, "gates": info,
                          "requirement": item.get("requirement")}
        elif iid == "SO-7" or "S6 result manifest" in (item.get("checks") or []):
            problems = {k: v for k, v in integrity.items() if v and k not in INFORMATIONAL}
            why = []
            if problems:
                why.append("log problems: " + ", ".join(f"{k} ({len(v)})" for k, v in problems.items()))
            if cov_s6a.get("missing_complete_run"):
                why.append(f"{len(cov_s6a['missing_complete_run'])} gate(s) R5 forces lack a complete run")
            items[iid] = {"status": "met" if not why else "not_met", "reason": "; ".join(why) or
                          "every execution listed, every commit descends from its registration commit, no forced "
                          "gate missing", "deciding": ["manifest.integrity", "manifest.coverage.S6a"],
                          "requirement": item.get("requirement")}
        elif iid == "SO-8" or any("scope statement" in c for c in item.get("checks") or []):
            items[iid] = {"status": "met", "reason": "stated in manifest.scope_statement: " + scope["statement"],
                          "deciding": [g["gate_id"] for g in scope["gates"]], "requirement": item.get("requirement")}
        else:
            # SO-6 (xval 1.3.1): the latest check record per check among those that ran under the policy in force at a
            # commit descending from its registration commit on a clean tree (_check_freshness, 'fresh'); the latest of
            # any freshness is listed as latest_any
            wanted = list(item.get("checks") or [])
            fr = fresh if fresh is not None else {}
            latest, latest_any = {}, {}
            for c in checks:
                if c.get("item") == iid:
                    latest_any[c.get("check")] = c
                    if (fr.get(c.get("execution_id")) or {}).get("counts", fresh is None):
                        latest[c.get("check")] = c

            def brief(c):
                f = fr.get(c["execution_id"]) or {}
                repo = c.get("repo") or {}
                return {"execution_id": c["execution_id"], "passed": c.get("passed"), "record": c["record"],
                        "policy_version": (c.get("policy") or {}).get("policy_version"),
                        "commit": repo.get("commit"), "repo_source": repo.get("source"), "repo_dirty": repo.get("dirty"),
                        "diff_sha256": repo.get("diff_sha256"), "n_untracked": len(repo.get("untracked") or []),
                        "untracked_sha256": repo.get("untracked_sha256"), "tree_verified": repo.get("tree_verified"),
                        "freshness": f.get("freshness"), "why": f.get("why")}
            info = [{"check": w, "latest": None if w not in latest else brief(latest[w]),
                     "latest_any": None if w not in latest_any else brief(latest_any[w])} for w in wanted]

            def label(w):
                return (fr.get(latest_any[w]["execution_id"]) or {}).get("freshness")
            uncounted = [w for w in wanted if w not in latest and w in latest_any]
            unchecked = [w for w in uncounted if label(w) == "unchecked"]
            dirty = [w for w in uncounted if label(w) == "fresh_dirty"]
            stale = [w for w in uncounted if w not in unchecked and w not in dirty]
            missing = [w for w in wanted if w not in latest_any]
            failing = [w for w in wanted if w in latest and not latest[w].get("passed")]
            if not missing and not failing and not uncounted and wanted:
                st, why = "met", ("the latest run of every check under the policy in force, at a commit descending "
                                  "from its registration commit and on a tree with no uncommitted change, passed")
            else:
                st = "not_met"
                why = "; ".join(x for x in (
                    ("no check record: " + ", ".join(missing)) if missing else "",
                    ("no check record under the policy in force at a commit descending from its registration commit "
                     "(stale): " + ", ".join(stale)) if stale else "",
                    ("latest check ran on a tree with uncommitted changes outside the results tree (fresh_dirty), not "
                     "counted: " + ", ".join(dirty)) if dirty else "",
                    ("freshness unchecked (git cannot decide descent here), not counted: " + ", ".join(unchecked))
                    if unchecked else "",
                    ("latest run failed: " + ", ".join(failing)) if failing else "") if x)
            items[iid] = {"status": st, "reason": why, "deciding": wanted, "checks": info,
                          "requirement": item.get("requirement")}
    return {"stage_complete": cov_s6a.get("complete", False), "items": items,
            "met": [k for k, v in items.items() if v["status"] == "met"],
            "not_met": [k for k, v in items.items() if v["status"] == "not_met"],
            "blocked": [k for k, v in items.items() if v["status"] == "blocked"],
            "note": "S6 is signed off only when both stages are complete and every item is met (rule R12, signoff.rule); "
                    "items whose gates are S6b-only are blocked within S6a."}


def _private_gate_ids(m: dict) -> set:
    return {gid for gid, g in m["gates"].items() if g.get("case_id") in PRIVATE_CASES} | \
        {x["gate_id"] for x in m["executions"] if x.get("private")}


def _redact_exec(x: dict) -> dict:
    out = {k: x.get(k) for k in PUBLIC_PRIVATE_EXEC_KEYS}
    out["private"] = True
    return out


def _redact_brief(b):
    if b is None:
        return None
    out = {"outcome": b.get("outcome"), "record_sha256": b.get("record_sha256")}
    if b.get("imported"):
        out["imported"] = True
    return out


def _redact_gate(g: dict, by_id: dict) -> dict:
    keep = ("stage", "tier", "kind", "label", "report_only", "signoff_eligible", "case_id", "data_status", "public",
            "registration_digest", "registration_unchanged_in", "n_executions", "status", "verdict", "decides")
    out = {k: g.get(k) for k in keep}
    out["private"] = True
    out["executions"] = [_redact_exec(by_id[e]) for e in g.get("executions") or [] if e in by_id]
    out["earlier_entry_executions"] = [{"outcome": e.get("outcome"), "record_sha256": by_id.get(
        e.get("execution_id"), {}).get("record_sha256")} for e in g.get("earlier_entry_executions") or []]
    for k in ("first_complete_run", "verdict_run"):
        out[k] = _redact_brief(g.get(k))
    out["latest"] = None if g.get("latest") is None else dict(_redact_brief(g["latest"]), flags=g["latest"].get("flags"))
    out["verdict_chain"] = [by_id[e]["record_sha256"] for e in g.get("verdict_chain") or [] if e in by_id]
    out["fixes"] = g.get("fixes")
    out["first_complete_run_caveat"] = g.get("first_complete_run_caveat")
    out["details"] = "private case: full entry in the private manifest supplement (removable RELEASE_LICENSING item)"
    return out


def split(m: dict) -> tuple:
    """(public manifest, private supplement or None) of a full manifest (decision D6)."""
    import copy
    priv_gates = _private_gate_ids(m)
    by_id = {x["execution_id"]: x for x in m["executions"]}
    pub = copy.deepcopy(m)
    pub["executions"] = [_redact_exec(x) if x.get("private") else x for x in m["executions"]]
    pub["gates"] = {gid: (_redact_gate(g, by_id) if gid in priv_gates else g) for gid, g in m["gates"].items()}
    pub["dropped_gates"] = {gid: ({"last_version": d.get("last_version"), "private": True} if gid in priv_gates else d)
                            for gid, d in (m.get("dropped_gates") or {}).items()}
    def is_private(e) -> bool:
        t = str(e)
        return PRIVATE_PREFIX in t or bool((by_id.get(t) or {}).get("private"))

    integ_pub = {k: [e for e in v if not is_private(e)] for k, v in m["integrity"].items()}
    integ_priv = {k: [e for e in v if is_private(e)] for k, v in m["integrity"].items()}
    pub["integrity"] = integ_pub
    pub["integrity_private_tree"] = {k: len(v) for k, v in integ_priv.items() if v}
    pub["private_supplement"] = ("the private case's executions and gates in full: a removable RELEASE_LICENSING "
                                 "item, not part of a public release" if priv_gates else None)
    if not priv_gates and not any(integ_priv.values()):
        return pub, None
    priv = {"manifest_schema": MANIFEST_SCHEMA + "-private", "manifest_version": MANIFEST_VERSION,
            "generated_utc": m["generated_utc"], "generated_on": m.get("generated_on"), "repo_head": m.get("repo_head"),
            "policy_in_force": m["policy_in_force"], "private_cases": list(PRIVATE_CASES),
            "executions": [x for x in m["executions"] if x.get("private")],
            "gates": {gid: m["gates"][gid] for gid in sorted(priv_gates) if gid in m["gates"]},
            "integrity": integ_priv,
            "note": "supplement of xval/results/s6/manifest.json (decision D6): the public manifest carries, for these "
                    "gates and executions, only the gate id, outcome, flags and record sha256"}
    return pub, priv


def write(h, out: Path | None = None) -> tuple:
    """Build the manifest and write it (atomically), split into the public manifest and, when a private case has
    executions, the private supplement <results>/private/manifest_private.json; returns (path, public manifest)."""
    m = build(h)
    pub, priv = split(m)
    path = Path(out) if out else h.store.root / "manifest.json"
    _atomic(path, dumps(pub))
    if priv is not None:
        ppath = (Path(out).with_name(Path(out).stem + "_private.json") if out else
                 h.private_store.root / "manifest_private.json")
        _atomic(ppath, dumps(priv))
    return path, pub


def _atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def summary_lines(m: dict) -> list:
    out = [f"policy in force {m['policy_in_force']['policy_version']} ({m['policy_in_force']['sha256'][:12]}), "
           f"{m['summary']['executions']} execution(s), integrity_ok {m['summary']['integrity_ok']}"]
    for st, c in m["coverage"].items():
        out.append(f"{st}: {len(c['passed'])}/{c['n_forced']} forced gates passed, {len(c['failed'])} failed, "
                   f"{len(c['missing_complete_run'])} without a complete run, complete {c['complete']}")
    for iid, it in m["signoff"]["S6a"]["items"].items():
        out.append(f"  {iid}: {it['status']} - {it['reason'][:160]}")
    return out


def dump_json(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False, default=str)
