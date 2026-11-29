"""Acceptance gate of the IES134 migration stage (FIX-D, 2026-11-25).

The IES134 stage used to count as finished as soon as the agent wrote a parseable ies134_results.json; whether the
migrated method's state actually satisfies the IES134 network equations was the agent's own statement.  This gate
makes the stage's success claim an independent check:

  1. The agent writes ``solution_base.json`` (the state of the ORIGINAL IES134 ``base`` condition computed by the
     proposed method, keyed by the ``global_id`` column of kit/reference/results.csv; prompts/ies134_gate.md).
  2. ``gate_workspace`` reads it, together with ies134_results.json, and runs the independent network-equation
     checker (studio/mcp/verify.py: ``rows_to_table``, ``solution_from_table``, ``check_solution``) for the carriers
     the method is responsible for (``carriers`` of ies134_results.json; the carriers present in the solution if
     that list is empty).  The case and the reference come from the orchestrator's read-only kit, never from the
     agent's writable copy in the workspace.
  3. Verdict (``accepted`` is True only for "pass"):
       pass               every responsible carrier complete and finite, every one of its checks ran and passed,
                          not a reference copy, ies134_results.json complete (10 suite keys)
       fail               at least one check ran and exceeded its tolerance
       unverified         a required field / element is missing or not finite, a field was rejected (no unit
                          suffix), or a check could not run (passed = None): never counted as passed
       reference_copy     every value of a responsible carrier equals the stored reference within REF_COPY_TOL
       missing            no / empty / unreadable solution_base.json although the method was declared applicable
       incomplete_results ies134_results.json lacks suite keys (solution otherwise passes)
       no_results         ies134_results.json missing or unparseable
       not_applicable     applicable = "no" (terminal; not accepted, no retry)
       adapted_only       applicable = "adapted" and only an adapted-case solution was given (terminal; the adapted
                          case is not the IES134 case, so the equations of IES134 cannot be checked)
       gate_error         the checker could not be loaded or crashed (fail closed)
  4. ``run_gated`` drives the bounded loop: on a retryable verdict the per-check residual summary is written to
     GATE_FEEDBACK.md and handed to the next session of the same agent, at most MAX_RETRIES (2) times.  The record of
     every attempt goes to gate.json.

The gate guards against two weaknesses of the checker found in the workflow review, independently of whether the
checker itself has been corrected: a check with passed = None is "未核验" and never passes the gate, and a carrier
must give every required field for every element of the case with a finite value (the heat / cold checks drop
non-finite residuals; an all-NaN state could otherwise pass).  Identity with the reference is a copy flag only:
a solution that adds noise above REF_COPY_TOL to the reference is not detected here (it is detected only by
reading the agent's code).

Entry points for callers (orchestrator.stage_ies134, exp_e1v2.py):
    load_verifier(pkg=None)                         -> verifier module
    gate_workspace(ies_dir, kit, ...)               -> gate dict (verdict, accepted, checks, feedback inputs)
    check_solution_gate(solution, kit, ...)         -> gate dict for an in-memory solution
    feedback_md(gate, attempt, max_attempts)        -> Markdown text for the agent
    needs_retry(gate)                               -> bool
    run_gated(ies_dir, kit, run_session, ...)       -> {"final": gate, "history": [...], "sessions": [...]}
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import json
import math
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE_VERSION = "ies134-gate/1 (2026-11-25)"
MAX_RETRIES = 2
REF_COPY_TOL = 1e-9
CARRIERS = ("electric", "gas", "heat", "cold")
SUITE_KEYS = ("base", "load_0.5", "load_0.8", "load_1.2", "load_1.5", "load_2.0", "init_far", "ill_init",
              "ill_topo", "ill_weak")
# canonical fields (studio/mcp/units.CANONICAL keys) each carrier must give for every element; p_Pa is optional
REQUIRED = {"electric": ("Vm_pu", "Va_deg"), "gas": ("P_gauge_kPa", "f_m3h"),
            "heat": ("m_kgs", "Ts_degC", "Tr_degC"), "cold": ("m_kgs", "Ts_degC", "Tr_degC")}
OPTIONAL = {"heat": ("p_Pa",), "cold": ("p_Pa",)}
RETRYABLE = ("no_results", "missing", "fail", "unverified", "reference_copy", "incomplete_results")
VERDICT_ZH = {"pass": "通过", "fail": "不通过", "unverified": "未核验", "reference_copy": "与存档参考解相同（抄参考解）",
              "missing": "缺少所提方法的解", "incomplete_results": "结果文件缺工况", "no_results": "没有有效结果文件",
              "not_applicable": "判为不适用", "adapted_only": "只给了适配算例的解，原 IES134 方程无法核验",
              "gate_error": "核验器出错"}
SOLUTION_FILE = "solution_base.json"
RESULTS_FILE = "ies134_results.json"
FEEDBACK_FILE = "GATE_FEEDBACK.md"
RECORD_FILE = "gate.json"


# ------------------------------------------------------------------------------------------------- loading
def load_verifier(pkg: str | None = None):
    """The independent checker module.  ``pkg`` (or $AI4R_VERIFIER_PKG) names an importable package holding a copy
    of studio/mcp (verify.py, units.py, envelope.py, __init__.py), e.g. "e1mcp" in an experiment root; otherwise
    studio.mcp of this repository checkout is imported (as studio.mcp, never as the SDK's ``mcp``)."""
    pkg = pkg or os.environ.get("AI4R_VERIFIER_PKG")
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        if pkg:
            if str(HERE) not in sys.path:
                sys.path.insert(0, str(HERE))
            return importlib.import_module(pkg + ".verify")
        repo = HERE.parents[1]
        if not (repo / "studio" / "mcp" / "verify.py").is_file():
            raise ImportError(f"studio/mcp/verify.py not found next to {HERE}; set AI4R_VERIFIER_PKG")
        if str(repo) not in sys.path:
            sys.path.insert(0, str(repo))
        return importlib.import_module("studio.mcp.verify")
    finally:
        sys.dont_write_bytecode = old


def _sha256(p: Path) -> str | None:
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except OSError:
        return None


def _jload(p: Path):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return None


def kit_case_path(kit: Path, condition: str) -> Path:
    kit = Path(kit)
    return kit / "case_ies134_abc1.json" if condition == "base" else kit / "conditions" / condition / "case.json"


def kit_reference_path(kit: Path, condition: str) -> Path:
    kit = Path(kit)
    return kit / "reference" / "results.csv" if condition == "base" else kit / "conditions" / condition / "reference" / "results.csv"


def _read_rows(p: Path) -> list:
    with open(p, "r", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def element_labels(case: dict, carrier: str, field: str) -> list:
    """Element ids (global ids of results.csv) the canonical field must cover."""
    c = case[carrier]
    if carrier == "electric":
        return [str(x) for x in c["bus_labels"]]
    pipe_fields = ("f_m3h", "m_kgs")
    items = c["pipes"] if field in pipe_fields else c["nodes"]
    return [str(x["label"]) for x in items]


def results_complete(res) -> tuple[bool, list]:
    """(complete, missing suite keys) for ies134_results.json (applicable = no needs no cases)."""
    if not isinstance(res, dict) or not res.get("applicable") or not res.get("verdict"):
        return False, list(SUITE_KEYS)
    if str(res.get("applicable")).lower() == "no":
        return True, []
    cases = res.get("cases") if isinstance(res.get("cases"), dict) else {}
    miss = [k for k in SUITE_KEYS if k not in cases]
    return not miss, miss


def responsible_carriers(res, solution) -> tuple[list, str]:
    """Carriers the method answers for: the declared ``carriers`` of ies134_results.json, else those in the
    solution.  Unknown names are dropped (reported by the caller through ``declared_raw``)."""
    decl = res.get("carriers") if isinstance(res, dict) else None
    if isinstance(decl, str):
        decl = [decl]
    decl = [str(c).strip().lower() for c in (decl or []) if str(c).strip().lower() in CARRIERS]
    if decl:
        return sorted(set(decl), key=CARRIERS.index), "declared in ies134_results.json"
    sol = [c for c in CARRIERS if isinstance(solution, dict) and c in solution]
    return sol, "carriers present in solution_base.json (none declared)"


# ------------------------------------------------------------------------------------------------- the gate
def _units_module(V):
    return importlib.import_module(V.__name__.rsplit(".", 1)[0] + ".units")


def _status(c):
    return "通过" if c.get("passed") is True else ("不通过" if c.get("passed") is False else "未核验")


def check_solution_gate(solution, kit: Path, condition: str = "base", carriers=None, verifier=None,
                        ref_tol: float = REF_COPY_TOL) -> dict:
    """Gate verdict for an in-memory solution {carrier: {field_with_unit: {global_id: value}}}.

    ``carriers``: the carriers the method is responsible for (None -> those present in the solution).  Carriers in
    the solution outside that set are ignored (listed in ``ignored_carriers``): they are not the method's output."""
    out = {"gate": GATE_VERSION, "condition": condition, "verdict": None, "accepted": False, "carriers": [],
           "ignored_carriers": [], "checks": [], "fields": {}, "rejected": [], "reference_copy": {},
           "max_dev_from_reference": {}, "ref_copy_tol": ref_tol, "problems_zh": []}
    if not isinstance(solution, dict) or not solution:
        out.update(verdict="missing", problems_zh=[f"{SOLUTION_FILE} 不存在、无法解析或为空"])
        return out
    V = verifier or load_verifier()
    U = _units_module(V)
    out["verifier"] = {"module": V.__name__, "sha256": _sha256(V.__file__)}
    case_p, ref_p = kit_case_path(kit, condition), kit_reference_path(kit, condition)
    case = json.loads(Path(case_p).read_text())
    spec = V.rows_to_table(_read_rows(ref_p))
    ref = V.solution_from_table(spec)
    out["sources"] = {"case_sha256": _sha256(case_p), "reference_sha256": _sha256(ref_p)}

    resp = [c for c in CARRIERS if c in (carriers if carriers is not None else solution)]
    resp = [c for c in resp if c in case]
    out["carriers"] = resp
    out["ignored_carriers"] = [c for c in solution if c not in resp]
    if not resp:
        out.update(verdict="unverified", problems_zh=["没有可核验的能流（声明的能流不在 IES134 算例中，或解中没有）"])
        return out

    canon, unverified, problems = {}, False, []
    for car in resp:
        fields = solution.get(car)
        if not isinstance(fields, dict) or not fields:
            unverified = True
            problems.append(f"{car}：方法负责该能流，但 {SOLUTION_FILE} 没有给出它的解")
            out["fields"][car] = {"present": False}
            continue
        c, _notes, rej = U.normalise_carrier(car, fields)
        if rej:
            unverified = True
            out["rejected"] += rej[:6]
            problems += [f"字段被拒绝：{r}" for r in rej[:3]]
        finfo = {}
        for fk in REQUIRED[car] + OPTIONAL.get(car, ()):
            labels = element_labels(case, car, fk)
            vals = c.get(fk)
            if vals is None:
                if fk in REQUIRED[car]:
                    unverified = True
                    finfo[fk] = {"given": False, "required": True, "n_expected": len(labels)}
                    problems.append(f"{car}.{fk}：缺少该字段（需要 {len(labels)} 个元件）")
                continue
            miss = [l for l in labels if l not in vals]
            nonfin = [l for l in labels if l in vals and not math.isfinite(vals[l])]
            unknown = [k for k in vals if k not in set(labels)]
            finfo[fk] = {"given": True, "n_expected": len(labels), "n_missing": len(miss), "missing": miss[:5],
                         "n_nonfinite": len(nonfin), "nonfinite": nonfin[:5], "n_unknown_ids": len(unknown),
                         "unknown_ids": unknown[:5]}
            if miss or nonfin:
                if fk in REQUIRED[car]:
                    unverified = True
                    problems.append(f"{car}.{fk}：缺 {len(miss)} 个元件、{len(nonfin)} 个非有限值"
                                    + (f"（如 {', '.join((miss or nonfin)[:3])}）" if miss or nonfin else "")
                                    + (f"；另有 {len(unknown)} 个未知编号（如 {', '.join(unknown[:3])}），"
                                       "编号应取 results.csv 的 global_id 列" if unknown else ""))
                else:            # incomplete / non-finite optional field (p_Pa): not used, the loop-law check runs
                    c.pop(fk, None)
                    finfo[fk]["used"] = False
                    problems.append(f"{car}.{fk}：不完整或含非有限值，未采用（改用回路压降核验）")
        out["fields"][car] = finfo
        canon[car] = c

    # independent network-equation checks (every check with passed None counts as 未核验)
    try:
        checks = V.check_solution(case, spec, canon, carriers=[c for c in CARRIERS if c in canon])
    except Exception as e:  # noqa: BLE001  (fail closed)
        out.update(verdict="gate_error", problems_zh=problems + [f"核验器异常：{type(e).__name__}: {e}"],
                   traceback=traceback.format_exc()[-2000:])
        return out
    out["checks"] = [{"name": k.get("name"), "status": _status(k), "passed": k.get("passed"), "value": k.get("value"),
                      "tolerance": k.get("tolerance"), "unit": k.get("unit"), "worst": k.get("worst"),
                      "note_zh": k.get("note_zh")} for k in checks]
    ran_by_car = {car: [k for k in checks if str(k.get("name", "")).split(".")[0] == car] for car in canon}
    for car, ks in ran_by_car.items():
        if not ks or any(k.get("passed") is None for k in ks):
            unverified = True
            problems.append(f"{car}：有方程组未能核验（{', '.join(k['name'] for k in ks if k.get('passed') is None) or '没有核验项'}）")
    failed = [k for k in checks if k.get("passed") is False]

    # identity with the stored reference (a copy is never accepted, even though it satisfies the equations)
    copies = []
    for car, m in canon.items():
        all_close, n_cmp = True, 0
        for fk in REQUIRED[car] + OPTIONAL.get(car, ()):
            if fk not in m:
                continue
            r = (ref.get(car) or {}).get(fk) or {}
            dev = 0.0
            for i, v in m[fk].items():
                if i in r and math.isfinite(v) and math.isfinite(r[i]):
                    n_cmp += 1
                    d = abs(v - r[i])
                    dev = max(dev, d)
                    if d > ref_tol:
                        all_close = False
                else:
                    all_close = False
            out["max_dev_from_reference"][f"{car}.{fk}"] = dev
        is_copy = all_close and n_cmp > 0
        out["reference_copy"][car] = is_copy
        if is_copy:
            copies.append(car)

    if failed:
        verdict = "fail"
    elif copies:
        verdict = "reference_copy"
        problems.append(f"{', '.join(copies)}：每个值都与存档参考解相同")
    elif unverified:
        verdict = "unverified"
    else:
        verdict = "pass"
    if copies and verdict == "fail":
        problems.append(f"{', '.join(copies)}：与存档参考解相同")
    out.update(verdict=verdict, accepted=verdict == "pass", problems_zh=problems)
    return out


def gate_workspace(ies_dir: Path, kit: Path, condition: str = "base", verifier=None,
                   ref_tol: float = REF_COPY_TOL) -> dict:
    """Gate verdict for an IES134 workspace (reads ies134_results.json and solution_base.json from ies_dir; the case
    and the reference from ``kit``, which must be the read-only kit, not ies_dir/kit)."""
    ies_dir = Path(ies_dir)
    res = _jload(ies_dir / RESULTS_FILE)
    complete, miss_keys = results_complete(res)
    base = {"gate": GATE_VERSION, "condition": condition, "accepted": False, "results_complete": complete,
            "results_missing_keys": miss_keys, "applicable": (res or {}).get("applicable") if isinstance(res, dict) else None,
            "agent_verdict": (res or {}).get("verdict") if isinstance(res, dict) else None,
            "declared_carriers_raw": (res or {}).get("carriers") if isinstance(res, dict) else None,
            "solution_sha256": _sha256(ies_dir / SOLUTION_FILE)}
    if not isinstance(res, dict) or not res.get("applicable") or not res.get("verdict"):
        return {**base, "verdict": "no_results", "problems_zh": [f"{RESULTS_FILE} 不存在、无法解析或缺 applicable / verdict"]}
    appl = str(res.get("applicable")).strip().lower()
    if appl == "no":
        return {**base, "verdict": "not_applicable", "problems_zh": ["智能体判为不适用；不作为迁移成功"]}
    sol = _jload(ies_dir / SOLUTION_FILE)
    if appl == "adapted" and isinstance(sol, dict) and not sol:
        return {**base, "verdict": "adapted_only", "problems_zh": ["只给了适配算例的解（solution_base.json 为空）；"
                                                                   "原 IES134 的网络方程无法核验，不作为迁移成功"]}
    carriers, why = responsible_carriers(res, sol)
    try:
        g = check_solution_gate(sol, kit, condition, carriers=carriers, verifier=verifier, ref_tol=ref_tol)
    except Exception as e:  # noqa: BLE001  (fail closed)
        return {**base, "verdict": "gate_error", "problems_zh": [f"核验器异常：{type(e).__name__}: {e}"],
                "traceback": traceback.format_exc()[-2000:]}
    g = {**base, **g, "carriers_source": why}
    if g["verdict"] == "pass" and not complete:
        g["verdict"] = "incomplete_results"
        g["problems_zh"] = g.get("problems_zh", []) + [f"{RESULTS_FILE} 缺少工况键：{', '.join(miss_keys)}"]
    g["accepted"] = g["verdict"] == "pass"
    g["verdict_zh"] = VERDICT_ZH.get(g["verdict"], g["verdict"])
    return g


def needs_retry(gate: dict) -> bool:
    return gate.get("verdict") in RETRYABLE


# ------------------------------------------------------------------------------------------------- feedback
def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.3g}"
    return str(v)


def feedback_md(gate: dict, attempt: int, max_attempts: int) -> str:
    """Per-check residual summary for the next session of the same agent (no reference values are shown)."""
    v = gate.get("verdict")
    lines = [f"# IES134 acceptance gate: attempt {attempt} of {max_attempts} -- verdict `{v}` "
             f"({VERDICT_ZH.get(v, v)})", "",
             "The IES134 stage is accepted only by this independent check of `solution_base.json` against the IES134 "
             "network equations (your own statement in the report does not count). Fix the cause below, regenerate "
             "`solution_base.json` FROM YOUR METHOD'S CODE, and update `ies134_results.json` / `REPORT_IES134.md` if "
             "your results change.", ""]
    if gate.get("carriers"):
        lines.append(f"Carriers checked (the method is responsible for them): {', '.join(gate['carriers'])}"
                     + (f"; ignored (not declared in `carriers`): {', '.join(gate['ignored_carriers'])}"
                        if gate.get("ignored_carriers") else ""))
        lines.append("")
    if gate.get("problems_zh"):
        lines.append("Problems:")
        lines += [f"- {p}" for p in gate["problems_zh"][:12]]
        lines.append("")
    if gate.get("checks"):
        lines += ["| check | status | residual | tolerance | unit | worst element |", "|---|---|---|---|---|---|"]
        for c in gate["checks"]:
            lines.append(f"| {c['name']} | {c['status']} | {_fmt(c['value'])} | {_fmt(c['tolerance'])} | "
                         f"{c.get('unit') or '-'} | {c.get('worst') or '-'} |")
        notes = [f"- {c['name']}: {c['note_zh']}" for c in gate["checks"] if c.get("passed") is not True and c.get("note_zh")]
        if notes:
            lines += ["", "Notes on the checks that did not pass:"] + notes[:10]
        lines.append("")
    hints = {
        "missing": "Write `solution_base.json` (format in the deliverables) for every carrier in `carriers`.",
        "no_results": "Write a valid `ies134_results.json` (applicable, verdict, all 10 suite keys).",
        "incomplete_results": "Add the missing suite keys to `ies134_results.json` (or `{\"skipped\": \"<reason>\"}`).",
        "unverified": "Give every required field for EVERY element of the carrier (keys = `global_id` of "
                      "`kit/reference/results.csv`), finite values only, with an explicit unit suffix "
                      "(Vm_pu, Va_deg | P_gauge_kPa, f_m3h | m_kgs, Ts_degC, Tr_degC, optional p_Pa).",
        "reference_copy": "The values are identical to the stored reference (or the iescore Newton baseline). "
                          "Compute the state with the PROPOSED method "
                          "from the condition's initial values and write that state; do not copy kit/reference or "
                          "the baseline's output.",
        "fail": "The residuals above are computed from YOUR state with the IES134 model (absolute gas pressure, "
                "Altshul friction, exponential temperature drop; see kit/README.md). Check units, sign conventions, "
                "the export of your state, and whether your iteration really converged on the IES134 equations.",
    }
    if v in hints:
        lines.append("What to do: " + hints[v])
    if attempt >= max_attempts:
        lines.append("")
        lines.append("This was the last attempt; the verdict above is final.")
    return "\n".join(lines) + "\n"


def retry_note(gate: dict) -> str:
    """Line appended to the agent's prompt for a gated retry (the details are in GATE_FEEDBACK.md)."""
    return ("\nNOTE (acceptance gate): your previous attempt in this folder was checked independently and NOT accepted "
            f"(verdict `{gate.get('verdict')}`). Read `{FEEDBACK_FILE}` first: it lists, per check, the residual, the "
            "tolerance and the worst element. Fix the cause, regenerate `solution_base.json` from your method's code, "
            "keep the other deliverables consistent, and reply with one line: verdict.\n")


# ------------------------------------------------------------------------------------------------- the loop
def write_record(ies_dir: Path, rec: dict):
    p = Path(ies_dir) / RECORD_FILE
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=str))
    tmp.replace(p)


def run_gated(ies_dir: Path, kit: Path, run_session, max_retries: int = MAX_RETRIES, condition: str = "base",
              verifier=None, can_start=None, stopped=None, on_gate=None, ref_tol: float = REF_COPY_TOL) -> dict:
    """Run the IES134 agent with the acceptance gate.

    run_session(attempt: int, note: str) -> dict   starts one agent session in ies_dir; ``note`` is "" for the first
                                                  attempt, else the retry note to append to the stage prompt.
    can_start() -> bool                           budget check before a retry (None: always).
    stopped() -> bool                             external stop (None: never); the loop returns without a verdict.
    on_gate(gate) -> None                         called with the verdict of every attempt (None: not called).
    Returns {"final": gate dict, "history": [...], "sessions": [...], "n_attempts", "stopped"}; gate.json is written
    after every attempt.  max_retries is capped at MAX_RETRIES."""
    ies_dir = Path(ies_dir)
    max_attempts = 1 + max(0, min(int(max_retries), MAX_RETRIES))
    rec = {"gate": GATE_VERSION, "max_attempts": max_attempts, "history": [], "sessions": [], "final": None,
           "stopped": False}
    if verifier is None:
        try:
            verifier = load_verifier()
        except Exception as e:  # noqa: BLE001
            verifier = e
    note = ""
    for attempt in range(1, max_attempts + 1):
        if attempt > 1 and can_start is not None and not can_start():
            rec["budget_exhausted_before_attempt"] = attempt
            break
        s = run_session(attempt, note)
        rec["sessions"].append(s)
        if stopped is not None and stopped():
            rec["stopped"] = True
            write_record(ies_dir, rec)
            return rec
        if isinstance(verifier, Exception):
            g = {"gate": GATE_VERSION, "verdict": "gate_error", "accepted": False,
                 "problems_zh": [f"无法载入核验器：{verifier}"]}
        else:
            g = gate_workspace(ies_dir, kit, condition, verifier=verifier, ref_tol=ref_tol)
        g["attempt"] = attempt
        if on_gate is not None:
            on_gate(g)
        rec["history"].append({k: g.get(k) for k in ("attempt", "verdict", "accepted", "carriers", "problems_zh",
                                                     "solution_sha256", "results_complete")}
                              | {"failed_checks": [c["name"] for c in g.get("checks", []) if c.get("passed") is False],
                                 "unchecked": [c["name"] for c in g.get("checks", []) if c.get("passed") is None]})
        rec["final"] = g
        rec["n_attempts"] = attempt
        # GATE_FEEDBACK.md always holds the latest verdict (also the final one, so no stale feedback remains)
        (ies_dir / FEEDBACK_FILE).write_text(feedback_md(g, attempt, max_attempts if needs_retry(g) else attempt))
        if not needs_retry(g) or attempt == max_attempts:
            break
        note = retry_note(g)
        write_record(ies_dir, rec)
    write_record(ies_dir, rec)
    return rec
