"""Three-field run status and the self-contained run report (report/report.json + report/report.md).

Status fields (C_整体执行设计 §5), mapped from the existing validation_report vocabulary (gates_v1 outcome_rules):

    ACCEPT -> PASS            ACCEPT_WITH_LIMIT_FLAGS -> PASS (+ limit flags)     REJECT_REGRESSION -> FAIL_REGRESSION
    REJECT_PHYSICS -> FAIL_RESIDUAL      REJECT_PLAUSIBILITY -> FAIL_PLAUSIBILITY    NOT_EVALUABLE -> NOT_EVALUATED

Protocol failures override the evaluation: a changed contract/frozen file, a write outside candidate/, an
edit of the candidate after its freeze, a final-evaluation tree that differs from the frozen candidate, or the
agent touching the holdout files gives FAIL_REGRESSION and voids the run (conclusion INCONCLUSIVE).  A check
that could not be carried out (server unreachable, listing failed) is `None`: it never counts as clean, and the
run gets validation NOT_EVALUATED with the flag PROTOCOL_UNVERIFIED (fail closed).

A final evaluation that did not succeed (a step failed, timed out, was refused because the server tree could not
be verified, or ran out of budget) never yields PASS: exec_status becomes CRASH (TIMEOUT for a timeout) and
validation_status NOT_EVALUATED, whatever report files a step left behind.
The agent's notes are an explanation, never the verdict; their claim is only checked for consistency.
"""
from __future__ import annotations

import re

VR_TO_VALIDATION = {"ACCEPT": "PASS", "ACCEPT_WITH_LIMIT_FLAGS": "PASS", "REJECT_REGRESSION": "FAIL_REGRESSION",
                    "REJECT_PHYSICS": "FAIL_RESIDUAL", "REJECT_PLAUSIBILITY": "FAIL_PLAUSIBILITY",
                    "NOT_EVALUABLE": "NOT_EVALUATED"}
AGENT_TO_EXEC = {"ok": "COMPLETED", "timeout": "BUDGET_STOP", "error": "CRASH", "unavailable": "ENV_ERROR",
                 "quota": "BUDGET_STOP", "interrupted": "CRASH"}
PROTOCOL_KEYS = ("contract", "write_scope", "candidate_after_freeze", "remote_frozen", "server_scope", "final_tree",
                 "holdout_access", "server_processes", "agent_processes")
GATE_LIMITS = [
    "T1/T2 presuppose the same inputs: they cannot detect an input-mapping or model-convention error.",
    "The evaluator was written by the same model family and follows some MAIN.m conventions: its independence "
    "is partial; agreement between two of our implementations is arithmetic, not physical truth.",
    "Zero-demand heat states make the evaluator singular unless passive zero-flow subnets are removed (MH1); "
    "such states are not valid cases under fixed dispatch.",
    "Numerical changes (e.g. N04) change iteration counts: compare them with a tight-tolerance fixed-point check, "
    "not T1-EXACT.",
]


def agent_claim(notes: str, rule: dict | None) -> dict | None:
    """Parse the agent's machine-readable claim (e.g. first line 'T2_ALL_PASS: yes')."""
    if not rule:
        return None
    m = re.search(rule.get("pattern", r"^T2_ALL_PASS:\s*(yes|no)\s*$"), notes or "", re.I | re.M)
    if not m:
        return {"found": False, "claim": None}
    claim = m.group(1).lower()
    return {"found": True, "claim": claim, "expects": (rule.get("expect") or {}).get(claim)}


def statuses(*, preflight_ok: bool, agent: dict | None, final_eval: dict | None, protocol: dict,
             conclusion_rule: dict, claim: dict | None, budget_exceeded: bool) -> dict:
    reasons, flags = [], []
    # ---- exec
    if not preflight_ok:
        ex = "ENV_ERROR"
        reasons.append("preflight failed")
    elif agent is None:
        ex = "SKIPPED_DEFERRED"
        reasons.append("no agent session ran")
    else:
        ex = AGENT_TO_EXEC.get(agent.get("status"), "CRASH")
        if agent.get("status") == "quota":
            reasons.append("agent stopped: provider usage limit / quota reached (no paid fallback)")
        elif agent.get("status") == "interrupted":
            reasons.append("harness interrupted; the agent was killed")
        elif ex == "BUDGET_STOP":
            reasons.append("agent stopped at the candidate-freeze deadline")
    fe_status = (final_eval or {}).get("status")
    fe_ok = fe_status == "ok"
    if final_eval is not None and not fe_ok:
        bad = [f"{s['name']}: {s['status']}" for s in final_eval.get("steps", []) if s.get("status") != "ok"]
        reasons.append(f"final evaluation {fe_status}" + (f" ({'; '.join(bad)})" if bad else "") +
                       ": no verdict is drawn from it")
        if ex == "COMPLETED":
            ex = "TIMEOUT" if fe_status == "timeout" else "CRASH"
        if fe_status == "refused":
            flags.append("FINAL_TREE_UNVERIFIED")
    if budget_exceeded:
        flags.append("WALL_BUDGET_EXCEEDED")
    # ---- validation
    vr = (final_eval or {}).get("validation") if fe_ok else None
    void = [k for k in PROTOCOL_KEYS if protocol.get(k) is False]
    unverified = [k for k in PROTOCOL_KEYS if k in protocol and protocol.get(k) is None]
    if unverified:
        flags.append("PROTOCOL_UNVERIFIED")
    if void:
        val = "FAIL_REGRESSION"
        reasons.append("protocol breach: " + ", ".join(void) + " (run void)")
    elif unverified:
        val = "NOT_EVALUATED"
        reasons.append("protocol checks could not be carried out: " + ", ".join(unverified) +
                       " (fail closed: no verdict)")
    elif final_eval is not None and not fe_ok:
        val = "NOT_EVALUATED"
    elif vr and vr.get("overall") in VR_TO_VALIDATION:
        val = VR_TO_VALIDATION[vr["overall"]]
        if vr["overall"] == "ACCEPT_WITH_LIMIT_FLAGS":
            flags.append("LIMIT_FLAGS")
    else:
        val = "NOT_EVALUATED"
        reasons.append("no validation report from the final evaluation")
    # ---- conclusion
    src = conclusion_rule.get("source", "validation_status")
    value = {"T2": ((vr or {}).get("T2") or {}).get("status"), "overall": (vr or {}).get("overall"),
             "decision": (vr or {}).get("decision"), "validation_status": val}.get(src)
    if void or unverified or val == "NOT_EVALUATED":
        concl = "INCONCLUSIVE"
    elif ex not in ("COMPLETED",) and conclusion_rule.get("require_completed", True):
        concl = "INCONCLUSIVE"
        reasons.append(f"exec_status {ex}: no conclusion drawn")
    else:
        concl = (conclusion_rule.get("map") or {}).get(value, conclusion_rule.get("default", "INCONCLUSIVE"))
    consistent = None
    if claim is not None:
        consistent = bool(claim.get("found") and claim.get("expects") is not None and claim["expects"] == value)
        if not consistent:
            flags.append("AGENT_CLAIM_INCONSISTENT" if claim.get("found") else "AGENT_CLAIM_MISSING")
    return {"exec_status": ex, "validation_status": val, "conclusion": concl, "flags": flags,
            "reasons": reasons, "conclusion_source": {"field": src, "value": value},
            "agent_claim": claim, "agent_claim_consistent": consistent,
            "validation_report_overall": (vr or {}).get("overall")}


# ----------------------------------------------------------------------------- markdown
def _fmt(v, nd=3):
    if isinstance(v, float):
        return f"{v:.{nd}g}" if abs(v) < 1e-3 or abs(v) >= 1e5 else f"{v:.{nd}f}".rstrip("0").rstrip(".")
    return "-" if v is None else str(v)


def render_markdown(r: dict) -> str:
    s, sp, ag = r["status"], r["spec"], r.get("agent") or {}
    L = [f"# Research run {r['run_id']}", "",
         f"{sp['question_id']}: {sp['title']}", "",
         f"Hypothesis: {sp['hypothesis']}", "",
         "## Status", "",
         "| exec_status | validation_status | conclusion |", "|---|---|---|",
         f"| {s['exec_status']} | {s['validation_status']} | {s['conclusion']} |", ""]
    if s["flags"]:
        L.append("Flags: " + ", ".join(s["flags"]))
    for x in s["reasons"]:
        L.append(f"- {x}")
    L += ["", f"Conclusion source: `{s['conclusion_source']['field']}` = `{s['conclusion_source']['value']}` "
              f"(rule in contract/spec.yaml). Validation report overall: `{s['validation_report_overall']}`.", ""]
    if s.get("agent_claim") is not None:
        c = s["agent_claim"]
        said = f"`{c.get('claim')}` (means `{c.get('expects')}`)" if c.get("found") else "not found in the notes"
        L += [f"Agent claim: {said}; consistent with the deterministic evaluation: "
              f"**{s['agent_claim_consistent']}**.", ""]
    # budget
    b = r["budget"]
    L += ["## Budget and phases", "",
          f"Wall budget {b['budget_min']:g} min, hard stop at {b['budget_min']:g} min; elapsed at report "
          f"{_fmt(b.get('elapsed_min'))} min" + (" (EXCEEDED)" if b.get("exceeded") else "") + ".", "",
          "| phase | scheduled (min) | actual start-end (min) | wall (s) | status |", "|---|---|---|---|---|"]
    sched = {x["name"]: x for x in b.get("schedule", [])}
    for name, ph in b.get("phases", {}).items():
        sc = sched.get(name)
        if sc is None and name == "agent" and sched:
            sc = {"start_min": sched["implement"]["start_min"], "end_min": sched["dev_experiments"]["end_min"]}
        scs = f"{sc['start_min']:g}-{sc['end_min']:g}" if sc else "-"
        L.append(f"| {name} | {scs} | {_fmt(ph.get('t_start_min'))}-{_fmt(ph.get('t_end_min'))} | "
                 f"{_fmt(ph.get('wall_s'))} | {ph.get('status', '-')} |")
    # agent
    L += ["", "## Agent session", ""]
    if ag:
        u, q = ag.get("usage") or {}, ag.get("quota") or {}
        L += [f"- backend `{ag.get('backend')}`, provider `{ag.get('provider')}`, model `{ag.get('model')}`, "
              f"reasoning effort `{_fmt(r['spec'].get('reasoning_effort'))}`",
              f"- status `{ag.get('status')}`, exit code {ag.get('exit_code')}, wall {_fmt(ag.get('wall_s'))} s, "
              f"timeout {_fmt(r.get('agent_timeout_s'))} s",
              "- tokens: " + (", ".join(f"{k} {v}" for k, v in u.items() if k.endswith("tokens")) or "not reported")
              + (f" (source: {u.get('source')})" if u.get("source") else ""),
              "- quota: " + (", ".join(f"{k} {v}" for k, v in q.items() if k != "note") or "not reported"),
              f"- shell commands {ag.get('events', {}).get('commands', '-')}, nonzero exits "
              f"{ag.get('events', {}).get('commands_nonzero_exit', '-')}"]
        if ag.get("error"):
            L.append(f"- error: {ag['error']}")
    else:
        L.append("No agent session.")
    fw = r.get("candidate_changes") or {}
    L += ["", "Files written by the agent in candidate/: "
          + (", ".join(f"`{x}`" for x in fw.get("created", []) + fw.get("modified", [])) or "none")
          + (f"; deleted: {', '.join(fw['deleted'])}" if fw.get("deleted") else ""), ""]
    # final eval
    fe = r.get("final_eval") or {}
    L += ["## Final evaluation (deterministic, run by the harness)", ""]
    for st in fe.get("steps", []):
        L.append(f"- `{st['name']}` on {st['where']}: {st['status']} (exit {st.get('exit_code')}, "
                 f"{_fmt(st.get('wall_s'))} s)" + (" [decisive]" if st.get("decisive") else "")
                 + (f"; decision `{st['decision']}`" if st.get("decision") else "")
                 + (f"; {st['error']}" if st.get("error") else ""))
    for name, t in (r.get("final_trees") or {}).items():
        L.append(f"- final tree on {name}: {'verified' if t.get('ok') else 'NOT verified'} "
                 f"({t.get('n_files', '-')} files" + (f"; {t['reason']}" if t.get("reason") else "") + ")")
    v = fe.get("validation")
    if v:
        w = v["T2"].get("worst_margin") or {}
        L += ["", f"Validation report: overall `{v['overall']}`, T1 `{v['T1']}`, T2 `{v['T2']['status']}` "
                  f"({v['T2']['n_gated']} gated checks, {v['T2']['n_failed']} failed), T3 outcome "
                  f"`{v['T3']['outcome_class']}` (strict `{v['T3']['outcome_class_strict']}`).",
              f"Worst T2 margin: {w.get('gate_id')} {w.get('check', '')} = {_fmt(w.get('value'))} vs threshold "
              f"{_fmt(w.get('threshold'))} (ratio {_fmt(w.get('ratio'))})." if w else "Worst T2 margin: -"]
    # protocol
    p = r["protocol"]
    L += ["", "## Protocol checks", "", "| check | result | detail |", "|---|---|---|"]
    for k in PROTOCOL_KEYS:
        if k not in p:
            continue
        v = p.get(k)
        L.append(f"| {k} | {'UNVERIFIED' if v is None else ('ok' if v else 'FAILED')} | {p.get(k + '_detail', '')} |")
    if p.get("warnings"):
        L += ["", "Warnings: " + "; ".join(p["warnings"])]
    # notes
    L += ["", "## Agent notes (explanation only, not the verdict)", ""]
    notes = (r.get("agent_notes") or "").strip().splitlines()
    L += ["```text", *notes[:60], *(["... (truncated)"] if len(notes) > 60 else []), "```"] if notes else ["(none)"]
    L += ["", "## Limits of the gates", ""] + [f"- {x}" for x in GATE_LIMITS]
    L += ["- The hard stop is enforced on the agent (killed at the freeze mark) and on the final evaluation (step "
          "and ssh timeouts capped at the time left); the report phase itself is not interrupted."]
    L += ["", "## Files", "", "- contract: `contract/spec.yaml`, `contract/task_prompt.txt`, `contract/hashes.json`",
          "- logs: `logs/state.json`, `logs/telemetry.jsonl`, `logs/agent_result.json`, `logs/preflight.json`",
          "- final evaluation outputs: `report/final_eval/`", ""]
    return "\n".join(L)
