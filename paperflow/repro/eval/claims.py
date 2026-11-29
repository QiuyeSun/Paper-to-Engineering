"""F5: the registered claims of the policy, decided mechanically from the entries' evaluated results.

    evaluate_claims(policy, results, tol_map, *, target) -> (checks 'F5:<claim id>', verdict claims[])

results: {entry id: EntryResult dict} built by evaluate.py with keys state, component, start, stop, target, ok
(the entry's binding validation leaves passed), chain_ok (no binding F1 / F2 failure), start_pinned (False: a
formulation start only the candidate reported, the pack has no formulation_start hook), physics_pinned (False: a
formulation whose F was not verified against the trusted physics off the root, XM.path NA; S9 harden round 3,
SEC-1; round 4: also False unless J.path passed; None for other kinds), converged, iterations,
counts {F, J, factorizations, solves, carrier:<c>:calls}, state_obj (CanonicalState), X, coc (F4 estimates),
evidence.

Kinds (claim.decision may refine):
  fewer_iterations   for every claimed state and every counting rule (claim.counting_rules, default iterations;
                     iterations | iterates | F | J | factorizations | solves | carrier_calls): component count <
                     compare_to count -> SUPPORTED; >= under every rule -> NEGATIVE (IES134: equal under every rule
                     -> NO_ADVANTAGE); each rule uniform but SUPPORTED under one and NEGATIVE under another ->
                     ASSUMPTION_SENSITIVE (the policy's claim_flip: the order flips across counting rules; IES134:
                     INCONCLUSIVE); otherwise mixed -> INCONCLUSIVE.  A self-reported formulation start gives
                     INCONCLUSIVE (the count could start anywhere, S9 harden REPAIR-C), and so does a formulation
                     whose F XM.path could not verify off the root (round 3, SEC-1: a surrogate F with the true root
                     reaches it in one step from any start)
  same_fixed_point   both states passed AGREE against the trusted reference (their 'ok') and agree with each other
                     within twice the Tier A bound (each is only guaranteed within one bound of the reference;
                     REPAIR-C, finding MATH-11) -> SUPPORTED, else NEGATIVE
  order_at_least     bound = decision.order (number) or decision.order_ref 'param:<name>' (policy rule param);
                     needs >= decision.min_estimates (2) F4 estimates in the asymptotic window, else INCONCLUSIVE;
                     min(est) >= bound (1 - decision.rel_slack) -> SUPPORTED, max(est) < that -> NEGATIVE
  converges_where_baseline_fails   over the registered starts of the claimed states: the starts where the
                     baseline fails; SUPPORTED when the component converges (ok) on all of them, NEGATIVE when on
                     none, INCONCLUSIVE when the baseline never fails (IES134: Wilson 95% intervals of the failure
                     rates; disjoint lower -> SUPPORTED, disjoint higher -> NEGATIVE, else NO_ADVANTAGE)
  identity           iterates equal within decision.rel (1e-10) relative (floor 1), same iteration count
  equivalence        a case transform's mapped-back state vs the full model's state at Tier A
An entry pair where either side failed its validation leaves or a binding F1 / F2 leaf (the policies' 'either run
fails F1 or F2') gives INCONCLUSIVE (never SUPPORTED).
compare_to 'reported:<id>' is decided by the R tier after the reveal (INCONCLUSIVE before; such a claim record carries
binding False, so the verdict's claim rule never blocks on it).

Report-only recounts (fewer_iterations with decision.recount; S9 harden C7): the same iterates recounted under the
registered alternative readings, appended to the claim's evidence as 'report-only qualifier: ...' lines and to the F5
detail; they never change the conclusion.
  mismatch_units [head_m, Pa]   the component's iterations to its first iterate whose trusted-unit-converted F meets
                                the job's stop (criterion residual, inf norm), the residual blocks declared in a
                                pressure unit (Pa, kPa, MPa, bar) or in metres of head (m) expressed in that unit with
                                rho = decision.recount.density_key and g = gravity_key (the case parameter, else the
                                ledger value: Liu's heat.gravity is an evaluator-only ledger entry)
  literal {rule, name, factor_key}   the compared run's iterations to its first outer iterate with
                                factor * |x_k[name] - x_{k-1}[name]| meeting the job's stop (Liu: the literal step-(12)
                                rule |dPhi_1| = c_m1 |dP_1|)
A recount whose stop is not reached within the recorded iterates is reported 'not reached'.
"""
from __future__ import annotations

import math
from typing import Mapping

import numpy as np

from ..api import library as L
from . import agree as AG
from . import rules as RU

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def count(res: Mapping, rule: str):
    c = res.get("counts") or {}
    if rule in ("iterations", "outer_only"):
        return res.get("iterations")
    if rule == "inner_total":
        # INTEG: a coordinator's trusted inner iterations (evaluate.inner_iterations of its replay); a component
        # without inner solves counts its own iterations
        if res.get("kind") == "coordinator":
            return c.get("inner_total")
        return res.get("iterations")
    if rule == "iterates":
        it = res.get("iterations")
        return None if it is None else it + 1
    if rule == "carrier_calls":
        vals = [v for k, v in c.items() if k.startswith("carrier:") and k.endswith(":calls")]
        return sum(vals) if vals else None
    return c.get(rule)


def _pairs(results: Mapping, comp: str, other: str, states, target: str, runs=None) -> list:
    """Entry pairs (same state, start, stop, sweep value) of comp and other; INTEG: when the claim's decision names
    its runs (decision.runs), only those entries pair (Liu C1 counts the paper-stop runs, C2 the tight runs)."""
    out = []
    runs = set(runs or ())
    for eid, r in sorted(results.items()):
        if r["component"] != comp or r["state"] not in states or r["target"] != target:
            continue
        if runs and eid not in runs:
            continue
        for eid2, r2 in sorted(results.items()):
            if runs and eid2 not in runs:
                continue
            if r2["component"] == other and r2["state"] == r["state"] and r2["start"] == r["start"] \
                    and r2["stop"] == r["stop"] and r2["target"] == target \
                    and r2.get("sweep_value") == r.get("sweep_value"):
                out.append((eid, r, eid2, r2))
    return out


def _runs(claim) -> list:
    r = (claim.get("decision") or {}).get("runs")
    return [x for x in r if isinstance(x, str)] if isinstance(r, list) else []


def unusable(r: Mapping, *, converged: bool = False, start: bool = False, physics: bool = False):
    """Why an entry result cannot decide a claim (None when it can): its binding validation leaves failed, a binding
    F1 / F2 leaf failed, it did not converge (converged=True), its formulation start is self-reported (start=True), or
    its formulation F was not verified against the physics off the root (physics=True; XM.path NA)."""
    if not r.get("ok"):
        return "not validated"
    if r.get("chain_ok") is False:
        return "fails F1 or F2"
    if converged and not r.get("converged"):
        return "did not converge"
    if start and r.get("start_pinned") is False:
        return "starts from a self-reported formulation start (the pack has no formulation_start hook)"
    if physics and r.get("physics_pinned") is False:
        return ("has a formulation F (XM.path) or J (J.path) that was not verified against the trusted physics off "
                "the root (its iteration count is not the paper's method's)")
    return None


def _decide_fewer(claim, results, target, values=None):
    rules = claim.get("counting_rules") or ["iterations"]
    pairs = [p for c in claim["components"]
             for p in _pairs(results, c, claim["compare_to"], claim["states"], target, _runs(claim))]
    if not pairs:
        return "INCONCLUSIVE", ["no entry pair for the claimed states"]
    ev, per_rule = [], {rule: [] for rule in rules}
    for eid, r, eid2, r2 in pairs:
        for x, rr in ((eid, r), (eid2, r2)):
            why = unusable(rr, converged=True, start=True, physics=True)
            if why:
                return "INCONCLUSIVE", [f"{x} {why}"]
        for rule in rules:
            a, b = count(r, rule), count(r2, rule)
            if a is None or b is None:
                return "INCONCLUSIVE", [f"counting rule {rule} not available for {eid}/{eid2}"]
            per_rule[rule].append("lt" if a < b else ("eq" if a == b else "gt"))
            ev.append(f"{eid} vs {eid2} {rule}: {a} vs {b}")
    verdicts = [v for vs in per_rule.values() for v in vs]
    by_rule = {rule: ("SUPPORTED" if all(v == "lt" for v in vs) else
                      "NEGATIVE" if all(v in ("eq", "gt") for v in vs) else "MIXED") for rule, vs in per_rule.items()}
    if all(v == "lt" for v in verdicts):
        concl = "SUPPORTED"
    elif target == "ies134" and all(v == "eq" for v in verdicts):
        concl = "NO_ADVANTAGE"
    elif all(v in ("eq", "gt") for v in verdicts):
        concl = "NEGATIVE"
    elif target != "ies134" and set(by_rule.values()) == {"SUPPORTED", "NEGATIVE"}:
        concl = "ASSUMPTION_SENSITIVE"
        ev.append("the order flips across counting rules: " +
                  ", ".join(f"{rule} {c}" for rule, c in by_rule.items()))
    else:
        concl = "INCONCLUSIVE"
    return concl, ev + recount_qualifiers(claim, pairs, values)


# ============================================================================================ report-only recounts
PRESSURE_PA = {"Pa": 1.0, "kPa": 1e3, "MPa": 1e6, "bar": 1e5}
HEAD_UNITS = ("m",)


def _first_met(vals, tol: float, strict: bool):
    for k, v in enumerate(vals):
        if v is not None and math.isfinite(v) and ((v < tol) if strict else (v <= tol)):
            return k
    return None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def recount_units(rd, unit: str, rho, g):
    """(iterations, reason): the first iterate whose F, with the pressure / head blocks expressed in `unit`
    ('head_m' or 'Pa'), meets the job's stop; None with a reason when it cannot be recounted."""
    if not rd or rd.get("F_iter") is None or not rd.get("eq_blocks"):
        return None, "no probed F at the iterates"
    if rd.get("criterion") != "residual" or rd.get("norm") != "inf":
        return None, f"stop rule {rd.get('criterion')}/{rd.get('norm')} is not a residual inf norm"
    tol = _num(rd.get("tol"))
    if tol is None:
        return None, "no stop tolerance"
    fac = []
    hit = False
    for b in rd["eq_blocks"]:
        u = str(b.get("unit") or "")
        f = 1.0
        if u in PRESSURE_PA or u in HEAD_UNITS:
            hit = True
            if rho is None or g is None or rho <= 0 or g <= 0:
                return None, "density or gravity not in the case"
            to_pa = PRESSURE_PA[u] if u in PRESSURE_PA else rho * g
            if unit == "Pa":
                f = to_pa
            elif unit == "head_m":
                f = to_pa / (rho * g)
            else:
                return None, f"unknown mismatch unit {unit}"
        fac.append((b["slice"], f))
    if not hit:
        return None, "no residual block in a pressure or head unit"
    vals = []
    for F in rd["F_iter"]:
        F = np.asarray(F, dtype=float)
        m = 0.0
        for sl, f in fac:
            v = F[sl]
            if v.size:
                m = max(m, float(np.max(np.abs(v))) * f)
        vals.append(m if np.all(np.isfinite(F)) else math.inf)
    k = _first_met(vals, tol, bool(rd.get("strict")))
    return k, (None if k is not None else "not reached within the recorded iterates")


def recount_literal(rd, X, name: str, factor):
    """(iterations, reason) under factor * |x_k[name] - x_{k-1}[name]| meeting the job's stop."""
    names = (rd or {}).get("layout_names") or []
    tol = _num((rd or {}).get("tol"))
    if X is None or name not in names or factor is None or tol is None:
        return None, "layout component, factor or tolerance unavailable"
    X = np.asarray(X, dtype=float)
    i = names.index(name)
    vals = [None] + [abs(factor) * abs(float(X[k, i]) - float(X[k - 1, i])) for k in range(1, X.shape[0])]
    k = _first_met(vals, tol, bool(rd.get("strict")))
    return k, (None if k is not None else "not reached within the recorded iterates")


def recount_rows(claim, pairs, values=None) -> list:
    """[{run, rule, compared_run, compared_rule, n, n_compared, order, reason}] of the registered recounts."""
    d = claim.get("decision") or {}
    rc = d.get("recount")
    if not isinstance(rc, Mapping):
        return []
    units = list(rc.get("mismatch_units") or d.get("mismatch_units") or [])
    lit = rc.get("literal") if isinstance(rc.get("literal"), Mapping) else None
    rules = claim.get("counting_rules") or ["iterations"]
    rows = []
    for eid, r, eid2, r2 in pairs:
        rd, rd2 = r.get("recount") or {}, r2.get("recount") or {}
        prm = {**dict(values or {}), **(rd.get("params") or {})}
        rho, g = _num(prm.get(rc.get("density_key"))), _num(prm.get(rc.get("gravity_key")))
        mine = [("own_units", r.get("iterations"), None)]
        for u in units:
            n, why = recount_units(rd, u, rho, g)
            mine.append((u, n, why))
        theirs = [(rule, count(r2, rule), None) for rule in rules]
        if lit:
            fac = _num({**dict(values or {}), **(rd2.get("params") or {})}.get(lit.get("factor_key")))
            n, why = recount_literal(rd2, r2.get("X"), str(lit.get("name")), fac)
            theirs.append((str(lit.get("rule", "literal")), n, why))
        for ra, na, wa in mine:
            for rb, nb, wb in theirs:
                if ra == "own_units" and rb in rules:
                    continue                      # the claim's own counts (in the evidence above)
                order = None if (na is None or nb is None) else ("lt" if na < nb else ("eq" if na == nb else "gt"))
                rows.append({"run": eid, "rule": ra, "compared_run": eid2, "compared_rule": rb, "n": na,
                             "n_compared": nb, "order": order, "reason": wa or wb})
    return rows


def recount_qualifiers(claim, pairs, values=None) -> list:
    rows = recount_rows(claim, pairs, values)
    if not rows:
        return []
    out = []
    for w in rows:
        a = "not reached" if w["n"] is None else w["n"]
        b = "not reached" if w["n_compared"] is None else w["n_compared"]
        tail = f" ({w['reason']})" if w["reason"] else ""
        out.append(f"report-only qualifier: {w['run']} {w['rule']} {a} vs {w['compared_run']} {w['compared_rule']} "
                   f"{b}: {w['order'] or 'n/a'}{tail}"[:300])
    orders = {w["order"] for w in rows if w["order"] is not None}
    summary = ("the order holds under every recount" if orders == {"lt"} else
               "the order flips under a recount" if orders and orders != {"lt"} else "no recount was evaluable")
    out.append(f"report-only qualifier: {summary} ({len(rows)} recounts; the conclusion uses the registered counting "
               f"rules only)")
    return out


class _Common:
    """The components of `ref` that `other` also holds with a finite value (INTEG: two candidate states of a claim
    are compared on what both carry, e.g. the integrated state has no coupling map while the coordinator's has)."""

    def __init__(self, ref, other):
        self.ref = ref
        keep = []
        for n in ref.names():
            try:
                v = other.get(n)
            except Exception:  # noqa: BLE001
                continue
            if v is not None and math.isfinite(float(v)):
                keep.append(n)
        self._names = keep

    def names(self):
        return list(self._names)

    def get(self, name):
        return self.ref.get(name)


PAIRWISE_FACTOR = 2.0


def pairwise_tolerances(tol: Mapping, factor: float = PAIRWISE_FACTOR) -> dict:
    """The Tier A map with every absolute bound times `factor` (two states that each agree with the reference within
    one bound agree with each other within two)."""
    return {q: dict(v, abs=float(v["abs"]) * factor) if isinstance(v, Mapping) and "abs" in v else v
            for q, v in tol.items()}


def _decide_same_fp(claim, results, target, tol_map, policy=None):
    pairs = [p for c in claim["components"]
             for p in _pairs(results, c, claim["compare_to"], claim["states"], target, _runs(claim))]
    if not pairs:
        return "INCONCLUSIVE", ["no entry pair"]
    ev, ok_all = [], True
    for eid, r, eid2, r2 in pairs:
        for x, why in ((eid, unusable(r)), (eid2, unusable(r2))):
            if why:
                return "INCONCLUSIVE", [f"{x} {why}"]
        if r.get("state_obj") is None or r2.get("state_obj") is None:
            return "INCONCLUSIVE", [f"{eid} or {eid2} has no state"]
        common = _Common(r2["state_obj"], r["state_obj"])
        tol = AG.tier_a_tolerances(policy, r["state"]) if policy is not None else tol_map
        rep = AG.compare_states(r["state_obj"], common, pairwise_tolerances(tol))
        ev.append(f"{eid} vs {eid2}: max ratio {rep['max_ratio']:.3g} of twice the Tier A bound over "
                  f"{rep['compared']} components")
        ok_all = ok_all and rep["ok"]
    return ("SUPPORTED" if ok_all else "NEGATIVE"), ev


def _bound(claim, policy):
    d = claim.get("decision") or {}
    if isinstance(d.get("order"), (int, float)) and not isinstance(d.get("order"), bool):
        return float(d["order"])
    ref = d.get("order_ref")
    if isinstance(ref, str) and ref.startswith("param:"):
        name = ref.split(":", 1)[1]
        for cid in claim["components"]:
            pv = (((policy.get("components") or {}).get(cid) or {}).get("rule_params") or {}).get(name)
            if pv is not None:
                return L.number(pv["value"] if isinstance(pv, Mapping) else pv)
    return None


def _decide_order(claim, results, target, policy):
    d = claim.get("decision") or {}
    bound = _bound(claim, policy)
    if bound is None:
        return "INCONCLUSIVE", ["no registered order bound"]
    need = int(d.get("min_estimates", 2))
    slack = float(d.get("rel_slack", 0.0))
    est, ev = [], []
    for eid, r in sorted(results.items()):
        if r["component"] in claim["components"] and r["state"] in claim["states"] and r["target"] == target:
            why = unusable(r)
            if why:
                return "INCONCLUSIVE", [f"{eid} {why}"]
            est += list(r.get("coc") or [])
            ev.append(f"{eid}: COC {[round(v, 3) for v in r.get('coc') or []]}")
    if len(est) < need:
        return "INCONCLUSIVE", ev + [f"{len(est)} asymptotic estimates < {need}"]
    lim = bound * (1.0 - slack)
    if min(est) >= lim:
        return "SUPPORTED", ev
    if max(est) < lim:
        return "NEGATIVE", ev
    return "INCONCLUSIVE", ev


def _decide_cwbf(claim, results, target):
    comp_ok, base_ok = {}, {}
    for eid, r in sorted(results.items()):
        if r["state"] not in claim["states"] or r["target"] != target:
            continue
        key = (r["state"], r["start"], r.get("sweep_value"))
        if r.get("start_pinned") is False:
            return "INCONCLUSIVE", [f"{eid} starts from a self-reported formulation start (the pack has no "
                                    "formulation_start hook)"]
        if r.get("physics_pinned") is False:
            return "INCONCLUSIVE", [f"{eid} {unusable({'ok': True, 'physics_pinned': False}, physics=True)}"]
        good = bool(r["ok"] and r.get("converged") and r.get("chain_ok") is not False)
        if r["component"] in claim["components"]:
            comp_ok[key] = good
        elif r["component"] == claim["compare_to"]:
            base_ok[key] = good
    keys = sorted(set(comp_ok) & set(base_ok), key=str)
    if not keys:
        return "INCONCLUSIVE", ["no paired starts"]
    if target == "ies134":
        n = len(keys)
        kc = sum(1 for k in keys if not comp_ok[k])
        kb = sum(1 for k in keys if not base_ok[k])
        lc, uc = wilson(kc, n)
        lb, ub = wilson(kb, n)
        ev = [f"failures component {kc}/{n} [{lc:.3f}, {uc:.3f}], baseline {kb}/{n} [{lb:.3f}, {ub:.3f}]"]
        if uc < lb:
            return "SUPPORTED", ev
        if ub < lc:
            return "NEGATIVE", ev
        return "NO_ADVANTAGE", ev
    fails = [k for k in keys if not base_ok[k]]
    if not fails:
        return "INCONCLUSIVE", ["the baseline converges on every registered start"]
    wins = [k for k in fails if comp_ok[k]]
    ev = [f"baseline fails on {len(fails)} starts; component converges on {len(wins)} of them"]
    if len(wins) == len(fails):
        return "SUPPORTED", ev
    if not wins:
        return "NEGATIVE", ev
    return "INCONCLUSIVE", ev


def _decide_identity(claim, results, target):
    rel = float((claim.get("decision") or {}).get("rel", 1e-10))
    pairs = [p for c in claim["components"]
             for p in _pairs(results, c, claim["compare_to"], claim["states"], target, _runs(claim))]
    if not pairs:
        return "INCONCLUSIVE", ["no entry pair"]
    ev = []
    for eid, r, eid2, r2 in pairs:
        Xa, Xb = r.get("X"), r2.get("X")
        if Xa is None or Xb is None or unusable(r) or unusable(r2):
            return "INCONCLUSIVE", [f"{eid} or {eid2} not validated (or fails F1 / F2)"]
        Xa, Xb = np.asarray(Xa), np.asarray(Xb)
        if Xa.shape != Xb.shape:
            return "NEGATIVE", [f"{eid}: {Xa.shape[0]} iterates vs {Xb.shape[0]}"]
        d = float(np.max(np.abs(Xa - Xb) / np.maximum(1.0, np.abs(Xb)))) if Xa.size else 0.0
        ev.append(f"{eid} vs {eid2}: max relative difference {d:.3g}")
        if not d <= rel:
            return "NEGATIVE", ev
    return "SUPPORTED", ev


def _decide_equivalence(claim, results, target, tol_map):
    return _decide_same_fp(claim, results, target, tol_map)


def evaluate_claims(policy: Mapping, results: Mapping, tol_map: Mapping, *, target: str, values=None) -> tuple:
    """values: {key: value} of the ledger (the fall-back source of a recount's density / gravity / factor)."""
    checks, out = [], []
    for claim in policy.get("claims") or []:
        cid = claim["id"]
        if not set(claim["states"]) & {r["state"] for r in results.values() if r["target"] == target}:
            continue
        kind = claim["kind"]
        by_r = str(claim.get("compare_to", "")).startswith("reported:")
        if by_r:
            concl, ev = "INCONCLUSIVE", ["compared with a published value: decided by the R tier"]
        elif kind == "fewer_iterations":
            concl, ev = _decide_fewer(claim, results, target, values)
        elif kind == "same_fixed_point":
            concl, ev = _decide_same_fp(claim, results, target, tol_map, policy)
        elif kind == "order_at_least":
            concl, ev = _decide_order(claim, results, target, policy)
        elif kind == "converges_where_baseline_fails":
            concl, ev = _decide_cwbf(claim, results, target)
        elif kind == "identity":
            concl, ev = _decide_identity(claim, results, target)
        elif kind == "equivalence":
            concl, ev = _decide_equivalence(claim, results, target, tol_map)
        else:  # pragma: no cover - schema enum
            concl, ev = "INCONCLUSIVE", [f"unknown claim kind {kind}"]
        status = {"SUPPORTED": "PASS", "NEGATIVE": "FAIL"}.get(concl, "NA")
        checks.append(RU.check(f"F5:{cid}", "F", status, state=",".join(claim["states"])[:96], entry=None,
                               binding=True, value=concl, threshold=None, label=concl, detail={"evidence": ev}))
        out.append({"id": cid, "conclusion": concl, "evidence": [e[:300] for e in ev][:20], "binding": not by_r})
    return checks, out
