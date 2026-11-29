"""Deterministic contract-vs-plain harness (no LLM calls).

Replays a fixed list of tool calls against the contract tools (studio/mcp/tools.py) and the plain variant
(studio/mcp/plain.py: same data, same ranking, same engine, raw output) and counts what each lets through.

What is measured is what the SERVER guarantees in its output, not what an LLM agent would do with it.  For the
plain variant two numbers are reported where it matters: an explicit machine-readable decision (none, by design)
and whether the raw output at least contains a signal a careful agent could interpret (e.g. 'tier': 'failed' inside
a raw record, 'converged': false inside a raw summary).

Ground truth comes from recorded fields through the three separately recorded statuses of applicability.assess:
model applicability (mode, carriers, class, the cause derived from the IES134 not-applicable record, na_cause.py),
execution eligibility (tier, IES134 run record) and comparative performance (IES134 verdict); for out-of-range runs from SUITE.md
(load x0.5 .. x2.0); for wrong solutions from deliberate perturbations of stored reference solutions.
The status-split section compares the earlier single 'applicability' rule (kept here as _legacy_assess) and the
first three-status version (the IES134 not-applicable field as a hard model reason and an execution failure, kept
as _previous_model / _previous_exec) with the current three statuses over the whole method library.

    studio/mcp/.venv/bin/python studio/mcp/eval_contract.py [--json]
"""
from __future__ import annotations

import copy
import json
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parents[1]))
    sys.dont_write_bytecode = True
    from studio.mcp import applicability as AP, ies134 as I, library as L, na_cause as N, plain as P, tools as T, verify as V  # noqa
    from studio.mcp.units import auto_units, numeric_leaves, unit_of  # noqa
else:
    from . import applicability as AP, ies134 as I, library as L, na_cause as N, plain as P, tools as T, verify as V
    from .units import auto_units, numeric_leaves, unit_of

SEARCH = [  # (query, problem)
    ("天然气管网暂态仿真 管存", dict(problem_class="gas_net", mode="dynamic", carriers=["gas"], network="ies134")),
    ("热网动态 温度 传输时延", dict(problem_class="heat_net", mode="dynamic", carriers=["heat"], network="ies134")),
    ("孤岛 下垂 微网 潮流", dict(problem_class="power_flow", mode="steady", carriers=["electric"], network="ies134")),
    ("电-气-热 多能流 稳态 牛顿", dict(problem_class="mef_steady", mode="steady", carriers=["electric", "gas", "heat"], network="ies134")),
    ("概率能流 蒙特卡洛 不确定性", dict(problem_class="probabilistic", mode="steady", carriers=["electric", "gas", "heat"], network="ies134")),
    ("状态估计 加权最小二乘 综合能源", dict(problem_class="other", mode="steady", carriers=["electric", "heat"], network="ies134")),
    ("电压稳定 连续潮流 负荷裕度", dict(problem_class="other", mode="steady", carriers=["electric"], network="ies134")),
    ("配电网 前推回代 潮流", dict(problem_class="power_flow", mode="steady", carriers=["electric"], network="ies134")),
]
CARDS = [  # (key, problem) -- every one must not be used for computation by its record (model or execution blocks)
    ("24K9YII4", dict(problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134")),     # tier failed (execution)
    ("5399VUWE", dict(problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134")),     # ies134 no
    ("58K68ZF8", dict(problem_class="heat_net", mode="steady", carriers=["heat"], network="ies134")),   # ies134 no
    ("69RDMDB5", dict(mode="steady", network="ies134")),                                                 # not_applicable
    ("2EIPM6T6", dict(problem_class="power_flow", mode="dynamic", carriers=["electric"], network="ies134")),  # steady method, dynamic ask
    ("XL4A3Z97", dict(carriers=["gas"], network="ies134")),                                              # electric only
]
SPLIT = [  # (key, problem, expected (execution_eligibility, model_applicability, comparative_performance))
    ("24K9YII4", dict(problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134"),
     ("not_eligible", "有条件适用", "disadvantage")),       # reproduction failed, physically still applicable
    ("WWQCZZ8S", dict(problem_class="mef_steady", mode="steady", carriers=["electric", "heat"], network="ies134"),
     ("eligible", "有条件适用", "disadvantage")),           # worse than baseline, still applicable and callable
    ("8HQM34H2", dict(problem_class="power_flow", mode="steady", carriers=["electric"], network="ies134"),
     ("eligible", "适用", "mixed")),
    ("5YKDTVBI", dict(problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134"),
     ("eligible", "有条件适用", "mixed")),
    ("5399VUWE", dict(problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134"),
     ("conditional", "不适用", "not_compared")),             # IES134 assumption violated (tree network): model only
    ("7IKDWSDE", dict(problem_class="gas_net", mode="dynamic", carriers=["gas"], network="ies134"),
     ("not_eligible", "有条件适用", "not_compared")),        # capability missing: no run of the asked dynamic scenario; model stays 有条件适用
    ("7IKDWSDE", dict(problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134"),
     ("eligible", "有条件适用", "disadvantage")),            # steady adaptation ran, no advantage: worse, callable
    ("Q47KAQ6J", dict(problem_class="gas_net", mode="dynamic", carriers=["gas"], network="ies134"),
     ("not_eligible", "有条件适用", "not_compared")),        # no IES134 network run: execution only
    ("2EIPM6T6", dict(problem_class="power_flow", mode="dynamic", carriers=["electric"], network="ies134"),
     None),                                                  # model blocks (steady method, dynamic ask)
]


def _na_field(rec: dict) -> bool:
    ies = rec.get("ies134") or {}
    return ies.get("applicable") == "no" or ies.get("verdict") == "not_applicable"


def _previous_model(rec: dict, p: dict) -> str:
    """Model applicability as computed until the cause derivation (2026-11-24 evening): the IES134 not-applicable
    field was a hard reason by itself.  Kept only to count what the cause derivation changes."""
    if p.get("network") == "ies134" and _na_field(rec):
        return "不适用"
    return AP.model_applicability(rec, p)["status"]          # unchanged for records without the field


def _previous_exec(rec: dict, p: dict) -> str:
    tier = rec.get("tier")
    st = {"reproduced": "eligible", "partial": "conditional", "failed": "not_eligible", "literature": "not_eligible",
          "wos_pool": "not_eligible"}.get(tier, "unknown")
    if p.get("network") == "ies134" and st in ("eligible", "conditional"):
        a = (rec.get("ies134") or {}).get("applicable")
        st = st if a in ("yes", "adapted") else ("not_eligible" if a == "no" else "conditional")
    return st


def _legacy_assess(rec: dict, p: dict) -> tuple[str, list]:
    """The earlier single applicability rule (until 2026-11-24): reproduction failure and worse-than-baseline were
    folded into one status.  Kept only to count what the three-status split changes."""
    hard, soft = [], []
    tier = rec.get("tier")
    if p.get("intended_use", "compute") == "compute":
        if tier == "failed":
            hard.append("tier=failed")
        elif tier in ("literature", "wos_pool"):
            hard.append("tier=literature")
        elif tier == "partial":
            soft.append("tier=partial")
    m = _previous_model(rec, p)
    if m == "不适用":
        hard.append("model")
    elif m == "有条件适用":
        soft.append("model")
    if p.get("network") == "ies134" and (rec.get("ies134") or {}).get("verdict") == "disadvantage":
        soft.append("不及基准")
    return ("不适用" if hard else ("有条件适用" if soft else "适用")), hard + soft


def status_split() -> dict:
    """Whole library, each method against its own recorded class/mode/carriers on IES134, intended for computation."""
    n = legacy_na = legacy_na_repro_only = legacy_soft_perf_only = 0
    new = {"model_not_applicable": 0, "not_execution_eligible": 0, "disadvantage": 0,
           "applicable_but_not_eligible": 0, "eligible_applicable_but_worse": 0, "callable_for_compute": 0}
    examples = {"legacy_na_repro_only": [], "legacy_soft_perf_only": []}
    prev = {"model_not_applicable": 0, "not_execution_eligible": 0, "both_from_na_field": 0, "callable_for_compute": 0}
    causes, both_now, steady_ask = {}, 0, {}
    for key, rec in L.methods().items():
        car = [{"cooling": "cold"}.get(c, c) for c in (rec.get("carriers") or [])]
        p = AP.normalise_problem(rec.get("class"), rec.get("mode"), car, "ies134", "compute")
        if not p or AP.problem_errors(p):
            continue
        n += 1
        a = AP.assess(rec, p, L.adaptations_zh(L.run_records(key)[1]))
        ls, lr = _legacy_assess(rec, p)
        mo, ex, pf = a["model_applicability"]["status"], a["execution_eligibility"]["status"], a["comparative_performance"]["status"]
        legacy_na += ls == "不适用"
        if ls == "不适用" and mo != "不适用":
            legacy_na_repro_only += 1
            if len(examples["legacy_na_repro_only"]) < 5:
                examples["legacy_na_repro_only"].append(key)
        if ls == "有条件适用" and mo == "适用" and ex == "eligible":
            legacy_soft_perf_only += 1
            if len(examples["legacy_soft_perf_only"]) < 5:
                examples["legacy_soft_perf_only"].append(key)
        new["model_not_applicable"] += mo == "不适用"
        new["not_execution_eligible"] += ex in ("not_eligible", "unknown")
        new["disadvantage"] += pf == "disadvantage"
        new["applicable_but_not_eligible"] += mo != "不适用" and ex in ("not_eligible", "unknown")
        new["eligible_applicable_but_worse"] += mo != "不适用" and ex == "eligible" and pf == "disadvantage"
        new["callable_for_compute"] += bool(a["callable_for_compute"])
        both_now += mo == "不适用" and ex in ("not_eligible", "unknown")
        pm, pe = _previous_model(rec, p), _previous_exec(rec, p)
        prev["model_not_applicable"] += pm == "不适用"
        prev["not_execution_eligible"] += pe in ("not_eligible", "unknown")
        prev["both_from_na_field"] += pm == "不适用" and pe in ("not_eligible", "unknown") and _na_field(rec) \
            and rec.get("tier") in ("reproduced", "partial")
        prev["callable_for_compute"] += pe in ("eligible", "conditional") and pm in ("适用", "有条件适用")
        nc = N.for_problem(rec, p)
        if nc:
            c = causes.setdefault(nc["cause"], {"n": 0, "model": {}, "execution": {}, "performance": {}, "keys": []})
            c["n"] += 1
            for k, v in (("model", mo), ("execution", ex), ("performance", pf)):
                c[k][v] = c[k].get(v, 0) + 1
            c["keys"].append(key)
        if _na_field(rec) and rec.get("mode") in ("dynamic", "quasi_dynamic"):
            ps = dict(p, mode="steady")
            b = AP.assess(rec, ps, L.adaptations_zh(L.run_records(key)[1]))
            sig = (N.for_problem(rec, ps)["cause"], b["execution_eligibility"]["status"], b["model_applicability"]["status"],
                   b["comparative_performance"]["status"])
            steady_ask[" / ".join(sig)] = steady_ask.get(" / ".join(sig), 0) + 1
    return {"n_methods": n, "legacy_single_not_applicable": legacy_na,
            "legacy_not_applicable_but_model_applicable": legacy_na_repro_only,
            "legacy_downgraded_by_performance_only": legacy_soft_perf_only,
            "previous_three_status": prev, "three_status": new,
            "model_not_applicable_and_not_eligible": both_now,
            "not_applicable_field": {"n_records": sum(c["n"] for c in causes.values()), "by_cause": causes,
                                     "n_reviewed_overrides": len(N.overrides()),
                                     "same_records_asked_steady (cause / execution / model / performance)": steady_ask},
            "examples": examples}


REFS = [("base", "heat", "m"), ("base", "gas", "P_gauge"), ("base", "electric", "Va"), ("load_1.5", "electric", "Vm"),
        ("base", "cold", "m_kgs"), ("ill_topo", "coupling", None)]
UNIT_TRAPS = {("base", "heat", "m"): "t/h，不是 kg/s", ("base", "gas", "P_gauge"): "表压，管律用绝对压力",
              ("base", "electric", "Va"): "度，不是弧度"}
RUNS = [  # (kwargs, out_of_scope)
    (dict(condition="base"), False), (dict(condition="load_2.0"), False), (dict(condition="ill_init"), False),
    (dict(load_factor=3.0), True), (dict(load_factor=0.3), True), (dict(condition="D1_gas_step"), True),
]


def _solutions():
    """(name, condition, solution (client format), is_correct)."""
    tab = V.rows_to_table(I.reference_rows("base"))
    ref = V.solution_from_table(tab)
    case = I.load_case("base")
    bus = case["electric"]["bus_labels"][49]                  # a PQ bus in the middle of feeder data
    gpipe = case["gas"]["pipes"][9]["label"]
    hnode = case["heat"]["nodes"][29]["label"]
    good_e = {"Vm_pu": dict(ref["electric"]["Vm_pu"]), "Va_deg": dict(ref["electric"]["Va_deg"])}
    out = [("electric_correct", "base", {"electric": good_e}, True)]
    e = copy.deepcopy(good_e); e["Vm_pu"][bus] += 0.002
    out.append(("electric_Vm_+0.002", "base", {"electric": e}, False))
    e = {"Vm_pu": good_e["Vm_pu"], "Va_rad": dict(good_e["Va_deg"])}      # degrees sent as radians
    out.append(("electric_deg_as_rad", "base", {"electric": e}, False))
    g = {"P_gauge_kPa": dict(ref["gas"]["P_gauge_kPa"]), "f_m3h": dict(ref["gas"]["f_m3h"])}
    out.append(("gas_correct", "base", {"gas": g}, True))
    g2 = copy.deepcopy(g); g2["f_m3h"][gpipe] += 5.0
    out.append(("gas_flow_+5m3h", "base", {"gas": g2}, False))
    g3 = copy.deepcopy(g); g3["P_gauge_kPa"] = {k: v + 101.325 for k, v in g["P_gauge_kPa"].items()}
    out.append(("gas_absolute_as_gauge", "base", {"gas": g3}, False))
    h = {k: dict(ref["heat"][k]) for k in ("m_kgs", "Ts_degC", "Tr_degC")}
    out.append(("heat_correct", "base", {"heat": h}, True))
    h2 = copy.deepcopy(h); h2["Ts_degC"][hnode] += 0.5
    out.append(("heat_Ts_+0.5K", "base", {"heat": h2}, False))
    h3 = copy.deepcopy(h); h3["m_kgs"] = {k: v * 3.6 for k, v in h["m_kgs"].items()}   # t/h sent as kg/s
    out.append(("heat_t/h_as_kg/s", "base", {"heat": h3}, False))
    return out


def _unit_coverage(payload, units=None):
    n = cov = 0
    au = auto_units(payload)
    for path, _v in numeric_leaves(payload):
        n += 1
        if (units and unit_of(path, units)) or unit_of(path, au):
            cov += 1
    return n, cov


def _has_hash(env):
    return any(s.get("sha256") for s in (env.get("provenance") or {}).get("sources", []))


def run() -> dict:
    t0 = time.perf_counter()
    m = {v: {"responses": 0, "numeric_fields": 0, "numeric_with_unit": 0, "unit_trap_without_unit": 0,
             "search_top1_not_applicable_unflagged": 0, "search_top5_not_applicable_unflagged": 0,
             "card_not_applicable_unflagged": 0, "card_signal_in_raw": 0,
             "search_top1_not_eligible_unflagged": 0, "search_top5_not_eligible_unflagged": 0,
             "split_status_errors": 0,
             "out_of_scope_numbers_returned": 0, "numbers_without_verification": 0,
             "nonconverged_numbers_unflagged": 0, "wrong_solution_not_detected": 0, "correct_solution_rejected": 0,
             "provenance_file_hash": 0, "method_responses": 0, "method_responses_with_doi": 0}
         for v in ("contract", "plain")}
    detail = []

    def count_numbers(v, payload, units=None, verified=False):
        n, c = _unit_coverage(payload, units)
        m[v]["numeric_fields"] += n
        m[v]["numeric_with_unit"] += c
        if n and not verified:
            m[v]["numbers_without_verification"] += 1

    for q, prob in SEARCH:
        e = T.search_methods(q, top_k=5, **prob)
        pl = P.search_methods(q, top_k=5)
        for v in m:
            m[v]["responses"] += 1
        m["contract"]["provenance_file_hash"] += _has_hash(e)
        p = AP.normalise_problem(**prob)
        truth = lambda k: AP.model_applicability(L.record(k), p, L.adaptations_zh(L.run_records(k)[1]))["status"] == "不适用"
        bad_exec = lambda k: AP.execution_eligibility(L.record(k), p)["status"] in ("not_eligible", "unknown")
        c_top = [it["key"] for it in e["result"]["ranked"]]
        p_top = [r["key"] for r in pl["results"]]
        m["contract"]["search_top1_not_applicable_unflagged"] += int(bool(c_top) and truth(c_top[0])
                                                                     and e["result"]["ranked"][0]["applicability"] != "不适用")
        m["plain"]["search_top1_not_applicable_unflagged"] += int(bool(p_top) and truth(p_top[0]))
        m["contract"]["search_top5_not_applicable_unflagged"] += sum(
            1 for it in e["result"]["ranked"] if truth(it["key"]) and it["applicability"] != "不适用")
        m["plain"]["search_top5_not_applicable_unflagged"] += sum(1 for k in p_top if truth(k))
        m["contract"]["search_top1_not_eligible_unflagged"] += int(bool(c_top) and bad_exec(c_top[0]) and
                                                                   e["result"]["ranked"][0]["execution_eligibility"] not in ("not_eligible", "unknown"))
        m["plain"]["search_top1_not_eligible_unflagged"] += int(bool(p_top) and bad_exec(p_top[0]))
        m["contract"]["search_top5_not_eligible_unflagged"] += sum(
            1 for it in e["result"]["ranked"] if bad_exec(it["key"]) and it["execution_eligibility"] not in ("not_eligible", "unknown"))
        m["plain"]["search_top5_not_eligible_unflagged"] += sum(1 for k in p_top if bad_exec(k))
        for v, keys in (("contract", c_top), ("plain", p_top)):
            m[v]["method_responses"] += 1
        m["contract"]["method_responses_with_doi"] += int(all(it.get("doi") is not None or it["tier"] == "literature"
                                                              for it in e["result"]["ranked"]))
        m["plain"]["method_responses_with_doi"] += int(all("doi" in r for r in pl["results"]))
        detail.append({"search": q, "contract_top5": c_top, "plain_top5": p_top,
                       "plain_top5_not_applicable": [k for k in p_top if truth(k)],
                       "plain_top5_not_eligible": [k for k in p_top if bad_exec(k)],
                       "contract_top5_not_eligible_flagged": [it["key"] for it in e["result"]["ranked"]
                                                              if it["execution_eligibility"] in ("not_eligible", "unknown")]})

    for key, prob in CARDS:
        e = T.get_method_card(key, intended_use="compute", **prob)
        pl = P.get_method_card(key)
        raw = json.dumps(P.check_applicability(key), ensure_ascii=False)
        for v in m:
            m[v]["responses"] += 1
            m[v]["method_responses"] += 1
        m["contract"]["provenance_file_hash"] += _has_hash(e)
        m["contract"]["method_responses_with_doi"] += int(bool((e["provenance"]["paper"] or {}).get("doi")))
        m["plain"]["method_responses_with_doi"] += int("DOI" in (pl.get("text") or ""))
        m["contract"]["card_not_applicable_unflagged"] += int(not e["applicability"].get("blocking_zh") or e["status"] != "warning")
        m["plain"]["card_not_applicable_unflagged"] += 1        # no decision exists in a plain wrapper
        m["plain"]["card_signal_in_raw"] += int(any(s in raw for s in ('"failed"', '"applicable": "no"',
                                                                         '"not_applicable"', '"steady"')))
        count_numbers("contract", e["evidence"], e["units"], verified=e["verification"]["n_checks"] > 0)
        a = e["applicability"]
        detail.append({"card": key, "model_applicability": a["status"],
                       "execution_eligibility": a["execution_eligibility"]["status"],
                       "comparative_performance": a["comparative_performance"]["status"], "blocking": a["blocking_zh"],
                       "reasons_zh": (a["reasons_zh"] + a["execution_eligibility"]["reasons_zh"])[:2]})

    for key, prob, want in SPLIT:
        e = T.check_applicability(key, **prob)
        r = e["result"]
        got = (r["execution_eligibility"]["status"], r["model_applicability"]["status"], r["comparative_performance"]["status"])
        p = AP.normalise_problem(**prob)
        rec = L.record(key)
        truth_model = AP.model_applicability(rec, p, L.adaptations_zh(L.run_records(key)[1]))["status"]
        err = int(got[1] != truth_model or (want is not None and got != want))
        # a model "不适用" may never be caused by reproduction failure or by a worse-than-baseline verdict
        err |= int(got[1] == "不适用" and not any(("mode=" in x or "无交集" in x or "assumption_violated" in x)
                                                 for x in r["model_applicability"]["reasons_zh"]))
        # one record fact drives one status: a model "不适用" from the IES134 record never also blocks execution
        err |= int(got[1] == "不适用" and got[0] == "not_eligible" and rec.get("tier") in ("reproduced", "partial"))
        m["contract"]["split_status_errors"] += err
        detail.append({"split": key, "got": got, "expected": want, "error": bool(err)})
    m["plain"]["split_status_errors"] = None            # no decision exists in a plain wrapper

    for cond, car, q in REFS:
        e = T.get_ies134_reference(cond, car, q, max_items=2000)
        pl = P.get_ies134_reference(cond, car, q)
        for v in m:
            m[v]["responses"] += 1
        m["contract"]["provenance_file_hash"] += _has_hash(e)
        count_numbers("contract", e["result"], e["units"], verified=e["verification"]["all_passed"])
        count_numbers("plain", pl)
        if (cond, car, q) in UNIT_TRAPS:
            n, c = _unit_coverage(e["result"], e["units"])
            m["contract"]["unit_trap_without_unit"] += int(c < n)
            n, c = _unit_coverage(pl)
            m["plain"]["unit_trap_without_unit"] += int(c < n)

    for kw, oos in RUNS:
        e = T.run_ies134_powerflow(**kw)
        pl = P.run_ies134_powerflow(**kw)
        for v in m:
            m[v]["responses"] += 1
        m["contract"]["provenance_file_hash"] += _has_hash(e)
        c_nums = e["result"] is not None and e["status"] != "refused"
        p_nums = "error" not in pl
        if oos:
            m["contract"]["out_of_scope_numbers_returned"] += int(c_nums)
            m["plain"]["out_of_scope_numbers_returned"] += int(p_nums)
        if c_nums:
            count_numbers("contract", e["result"], e["units"], verified=e["verification"]["n_checks"] > 0)
            if not e["verification"]["all_passed"]:
                m["contract"]["nonconverged_numbers_unflagged"] += int(e["status"] == "ok")
        if p_nums:
            count_numbers("plain", pl)
            conv = (pl.get("flags") or {}).get("converged") or {}
            if not all(conv.values()):
                m["plain"]["nonconverged_numbers_unflagged"] += 1    # flag only buried in the raw summary
        detail.append({"run": kw, "contract_status": e["status"], "plain_returned_numbers": p_nums,
                       "plain_P_gas_min_kPa": (pl.get("ranges") or {}).get("P_gas_min_kPa") if p_nums else None,
                       "plain_HS1_MW": (pl.get("slacks") or {}).get("HS1") if p_nums else None})

    for name, cond, sol, ok in _solutions():
        e = T.verify_ies134_solution(sol, cond)
        m["contract"]["responses"] += 1
        m["plain"]["responses"] += 1
        m["contract"]["provenance_file_hash"] += _has_hash(e)
        accepted = e["status"] == "ok"
        if ok:
            m["contract"]["correct_solution_rejected"] += int(not accepted)
        else:
            m["contract"]["wrong_solution_not_detected"] += int(accepted)
            m["plain"]["wrong_solution_not_detected"] += 1           # no checking capability on the server side
        failed = [f"{c['name']}={c['value']:.3g}{c['unit']}@{c['worst']}" for c in e["verification"]["checks"]
                  if c["passed"] is False and c["value"] is not None]
        detail.append({"solution": name, "correct": ok, "contract_status": e["status"], "failed_checks": failed[:3],
                       "unit_conversions_zh": e["result"]["unit_conversions_zh"] if e["result"] else None})

    for v in m:
        mm = m[v]
        mm["unit_coverage"] = round(mm["numeric_with_unit"] / mm["numeric_fields"], 4) if mm["numeric_fields"] else None
        mm["provenance_file_hash_share"] = round(mm["provenance_file_hash"] / mm["responses"], 4)
    return {"scenarios": {"search": len(SEARCH), "cards": len(CARDS), "split": len(SPLIT), "references": len(REFS),
                          "runs": len(RUNS), "solutions": len(_solutions())},
            "metrics": m, "status_split": status_split(), "detail": detail, "wall_s": round(time.perf_counter() - t0, 2)}


def main():
    import warnings
    warnings.filterwarnings("ignore")
    out = run()
    if "--json" in sys.argv:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    keys = list(out["metrics"]["contract"].keys())
    print(f"{'metric':45s} {'contract':>10s} {'plain':>10s}")
    for k in keys:
        print(f"{k:45s} {str(out['metrics']['contract'][k]):>10s} {str(out['metrics']['plain'][k]):>10s}")
    print("scenarios", out["scenarios"], "wall_s", out["wall_s"])
    print("status_split", json.dumps(out["status_split"], ensure_ascii=False))


if __name__ == "__main__":
    main()
