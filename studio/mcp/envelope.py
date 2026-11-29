"""The domain-aware result envelope (contract p2e-domain-contract/1).

    {
      "contract":      "p2e-domain-contract/1",
      "tool":          tool name,
      "status":        "ok" | "warning" | "refused" | "error",
      "message_zh":    one line for the agent / user,
      "result":        the payload (None when refused),
      "units":         {dotted field path or glob pattern: unit}  -- every numeric field of result is covered,
      "provenance":    {"sources": [{path, sha256, exists, role}], "paper": {...} | None, "engine": {...} | None,
                        "server": {name, version, variant}, "generated_utc"},
      "evidence":      what the platform's records say (reproduction tier, IES134 verdict, baseline) | None,
      "applicability": {"status": "适用" | "有条件适用" | "不适用" | "未判定"   (= model applicability only),
                        "reasons_zh": [...],
                        "execution_eligibility":   {"status": eligible | conditional | not_eligible | unknown, ...},
                        "model_applicability":     {"status": 适用 | 有条件适用 | 不适用 | 未判定, ...},
                        "comparative_performance": {"status": advantage | parity | disadvantage | mixed | not_compared},
                        ...}   -- three separately recorded statuses, never derived from one another,
      "verification":  {"checks": [{name, passed, value, tolerance, unit, worst, note_zh}], "n_checks",
                        "n_failed", "all_passed", "contract_self_check": {...}}
    }

A refusal (status "refused") says in ``applicability.refusal_kind`` whether a coverage limit ("coverage": model
status 未判定 or the method's assessed status) or a genuine model mismatch ("model_mismatch": 不适用) caused it.

``verification.checks`` only lists checks this server actually ran for this call; recorded results of earlier
runs go to ``evidence``.  A check with passed = None is "未核验" (it could not run for this output: missing fields,
non-finite residuals, an empty element set, or no independent check exists) and is never counted as passed.  Each
check carries ``required``: a required check that did not run makes the overall verdict "未核验"; a check marked
required = False is out of the output's scope (e.g. a carrier the tool does not compute) and is only listed.

    verification.verdict      "pass"   every required check ran and passed (at least one ran)
                              "fail"   at least one check ran and failed
                              "未核验"  nothing failed, but some required check did not run (or none ran);
                                       verification.not_verified names them, with the reason in each note_zh
    verification.all_passed   verdict == "pass"
    verification.conclusion   {"allowed", "label_zh", "reasons_zh"}: the use rule for the numbers in result
                              pass  -> allowed, label "已独立核验"
                              未核验 -> allowed, label "未独立核验": the numbers may be returned as a conclusion only
                                       with that label and the stated reasons (they are not refused)
                              fail  -> not allowed: a failed check blocks the numbers from being a conclusion
                              blockers (non-convergence, failed identity / data-protection checks, unresolved pinned
                              inputs) -> not allowed, whatever the verdict
                              an item with required = False never changes the verdict, even when it fails
                              (listed in failed_informational)

``gate_checks`` (identity / data-protection checks of an execution tool, kept in ``result.identity_checks`` and out of
``verification.checks``) take part in the verdict only when they could not run: a required gate check with passed =
None makes the verdict "未核验" (it is named in ``not_verified`` / ``not_verified_gate``), never "pass".  A gate check
with passed = False is not a verification failure but a blocker: the caller passes it in ``blockers_zh``.

The contract self-check is run on every envelope: numeric fields of ``result`` without a declared unit are listed and
turn the status into "warning".
"""
from __future__ import annotations

import datetime as _dt
import math

from . import CONTRACT, __version__
from .units import auto_units, uncovered

STATUSES = ("ok", "warning", "refused", "error")
APPLICABILITY = ("适用", "有条件适用", "不适用", "未判定")


def check(name: str, passed: bool | None, value=None, tolerance=None, unit: str | None = None, worst=None,
          note_zh: str = "", *, required: bool = True, **extra) -> dict:
    """One verification item.  passed None = not checkable (missing data), reported, never counted as passed.
    required False = outside the output's scope (listed only, does not affect the verdict).  ``extra`` adds
    element-level detail such as n_elements / not_verified_ids."""
    def _f(x):
        try:
            return None if x is None else float(x)
        except (TypeError, ValueError):
            return x
    if passed is not None:
        passed = bool(passed)
    v = _f(value)
    if isinstance(v, float) and not math.isfinite(v):     # JSON has no inf/nan: report as None + note
        v = None
        passed = False if passed is not None else None
        note_zh = (note_zh + "；" if note_zh else "") + "残差不是有限数（解中含 nan/inf 或除零）"
    d = {"name": name, "passed": passed, "value": v, "tolerance": _f(tolerance), "unit": unit,
         "worst": worst, "note_zh": note_zh, "required": bool(required)}
    d.update(extra)
    return d


VERDICT_LABEL_ZH = {"pass": "已独立核验", "未核验": "未独立核验", "fail": "核验未通过"}


def verification(checks: list | None = None, blockers_zh: list | None = None, gate_checks: list | None = None) -> dict:
    """Summary of the checks run for this call: counts, the overall verdict and the conclusion rule (module doc).
    gate_checks: identity / data-protection checks (module doc); a required one that did not run -> 未核验."""
    checks = list(checks or [])
    blockers = [b for b in (blockers_zh or []) if b]
    ran = [c for c in checks if c.get("passed") is not None]
    failed_all = [c for c in ran if not c["passed"]]
    failed = [c for c in failed_all if c.get("required", True)]          # informational items never block
    not_run = [c for c in checks if c.get("passed") is None]
    gate_not_run = [c for c in (gate_checks or []) if c.get("passed") is None and c.get("required", True)]
    not_run_req = [c for c in not_run if c.get("required", True)] + gate_not_run
    if failed:
        verdict = "fail"
    elif not_run_req or not ran:
        verdict = "未核验"
    else:
        verdict = "pass"
    if verdict == "fail":
        reasons = [f"{c['name']} 未通过" + (f"（{c['note_zh']}）" if c.get("note_zh") else "") for c in failed]
    elif verdict == "未核验":
        reasons = [f"{c['name']}：{c.get('note_zh') or '未核验'}" for c in not_run_req] or ["本次没有可运行的独立核验项"]
    else:
        reasons = [f"{len(ran)} 项独立核验全部通过"]
    allowed = verdict != "fail" and not blockers
    label = VERDICT_LABEL_ZH[verdict]
    if blockers and verdict != "fail":
        label = "不能作为结论"
    if verdict == "未核验" and ran and not blockers:
        label += f"（已运行的 {len(ran)} 项通过，{len(not_run_req)} 项未核验）"
    summary = {"pass": f"全部 {len(ran)} 项必需核验已运行并通过",
               "fail": f"{len(failed)} 项核验未通过：" + "、".join(c["name"] for c in failed[:8]),
               "未核验": (f"{len(ran)} 项通过、{len(not_run_req)} 项未核验：" + "、".join(c["name"] for c in not_run_req[:8])
                         if not_run_req else "没有可运行的独立核验项")}[verdict]
    return {"checks": checks, "n_checks": len(ran), "n_failed": len(failed_all), "n_not_checkable": len(not_run),
            "n_not_verified_required": len(not_run_req),
            "n_not_applicable": len(not_run) - (len(not_run_req) - len(gate_not_run)),
            "not_verified_gate": [c["name"] for c in gate_not_run],
            "failed": [c["name"] for c in failed], "not_verified": [c["name"] for c in not_run_req],
            "failed_informational": [c["name"] for c in failed_all if not c.get("required", True)],
            "verdict": verdict, "summary_zh": summary, "all_passed": verdict == "pass",
            "conclusion": {"allowed": allowed, "label_zh": label,
                           "reasons_zh": (blockers + reasons) if blockers else reasons,
                           "blockers_zh": blockers}}


def applicability(status: str = "未判定", reasons_zh=None, **extra) -> dict:
    assert status in APPLICABILITY, status
    d = {"status": status, "reasons_zh": list(reasons_zh or [])}
    d.update(extra)
    return d


def envelope(tool: str, result, *, units: dict | None = None, sources: list | None = None, paper: dict | None = None,
             engine: dict | None = None, evidence=None, applicability_: dict | None = None,
             checks: list | None = None, status: str = "ok", message_zh: str = "", variant: str = "contract",
             blockers_zh: list | None = None, gate_checks: list | None = None) -> dict:
    assert status in STATUSES, status
    # units: explicit declarations win; fields whose name carries a known unit suffix are declared from it
    auto = auto_units(result) if result is not None else {}
    if isinstance(evidence, (dict, list)):
        auto.update(auto_units({"evidence": evidence}))
    units = {**auto, **dict(units or {})}
    ver = verification(checks, blockers_zh, gate_checks)
    miss = uncovered(result, units) if result is not None else []
    if isinstance(evidence, (dict, list)):
        miss += uncovered({"evidence": evidence}, units)
    ver["contract_self_check"] = {"numeric_fields_without_unit": miss, "passed": not miss}
    if miss and status == "ok":
        status = "warning"
        message_zh = (message_zh + "；" if message_zh else "") + f"有 {len(miss)} 个数值字段缺单位声明"
    if checks and ver["n_failed"] and status == "ok":
        status = "warning"
    if status in ("refused", "error"):
        ver["conclusion"] = {"allowed": False, "label_zh": "无可用结论",
                             "reasons_zh": ["status 为 " + status + "：" + (message_zh or "未给出数值结果")], "blockers_zh": []}
    return {
        "contract": CONTRACT,
        "tool": tool,
        "status": status,
        "message_zh": message_zh,
        "result": result,
        "units": units,
        "provenance": {
            "sources": list(sources or []),
            "paper": paper,
            "engine": engine,
            "server": {"name": "p2e-mcp", "version": __version__, "variant": variant},
            "generated_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "evidence": evidence,
        "applicability": applicability_ or applicability(),
        "verification": ver,
    }


def coverage_applicability(reasons_zh: list, *, problem=None, model_status: str = "未判定", **extra) -> dict:
    """Applicability of a refusal caused by a registration / coverage limit (unregistered scenario, condition not
    covered by the migration or validation record, tool scope).  The model status is NOT '不适用': the limit says
    nothing about the physics.  Callers pass the method's assessed model status when they know it."""
    return applicability(model_status, reasons_zh, problem=problem, refusal_kind="coverage",
                         refusal_note_zh="拒绝原因是登记或覆盖范围，不是模型不适用", **extra)


def model_mismatch_applicability(reasons_zh: list, *, problem=None, **extra) -> dict:
    """Applicability of a refusal caused by a genuine model mismatch (e.g. a steady engine asked for a dynamic
    scenario, a load level outside the validity of the case's control model)."""
    return applicability("不适用", reasons_zh, problem=problem, refusal_kind="model_mismatch", **extra)


def refused(tool: str, reasons_zh: list, *, applicability_: dict | None = None, sources=None, paper=None,
            evidence=None, problem=None, message_zh: str = "") -> dict:
    """A refusal: no numbers, the reasons and what to do instead.  ``applicability_`` states why: a coverage limit
    (coverage_applicability, model status 未判定 or the method's assessed status, the default) or a genuine model
    mismatch (model_mismatch_applicability, '不适用')."""
    appl = applicability_ or coverage_applicability(reasons_zh, problem=problem)
    return envelope(tool, None, sources=sources, paper=paper, evidence=evidence, applicability_=appl,
                    status="refused", message_zh=message_zh or "超出记录的适用范围，未执行：" + "；".join(reasons_zh))


def error(tool: str, message_zh: str, **kw) -> dict:
    return envelope(tool, None, status="error", message_zh=message_zh, **kw)
