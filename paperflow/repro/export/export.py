"""WP6 export: IES-Results v1.1 packages of evaluated S9 entries (R9).

    res, info = substituted_system(case_doc, state, pack=pack)        iescore SystemResult at the candidate's state
    rows, hinfo = history_rows(pack, entry_kind, case_doc, job, trace) evaluator-recomputed convergence_history
    p = export_package(out_dir, verdict=..., ...)                      package.json path (iesresults export_result)
    recs = export_run(run, out_root, names=None)                       every registered package of a run whose
                                                                       verdict passed (refuses failing verdicts)

How a package is made (s9_design R9):
  * the case document (pristine, the job's own case) is turned into iescore networks with the WP2 carrier readers
    (problems/netdoc.py); the candidate's coupling powers set the inputs of the coupling units exactly as the trusted
    carrier solves do (problems/carriers.py: an injection at every non-slack port);
  * iescore.system.solve_system gives the SystemResult skeleton, whose electric and heat results are then replaced by
    ZERO-ITERATION rebuilds AT THE CANDIDATE'S STATE (problems/state_maps.rebuild_electric / rebuild_thermal), so every
    value written is a function of the frozen candidate's returned state;
  * convergence_history rows (carrier 'system') are recomputed by trusted code from the candidate's verified iterates:
    formulations: trusted residual rows of the state at every Newton iterate (pack.state_of + pack.residual_rows);
    coordinators: |x_k - G(x_k)|_inf over the trusted map G (pack.coordinator_map) and the iterates themselves;
  * run.method carries the digests of the card, candidate (candidate_digest = sha256(SHA256SUMS) of the frozen round,
    and the evaluator's tree digest), ledger, policy and verdict (iesresults run_extra);
  * a package registered on a SWEEP entry (Liu: ies134_abc1_integrated on ies.abc1.tight) takes the sub-entry the paper
    pack's transfer registration selects (ies134_transfer.yaml exports.start_selection; select_sweep_entry): the
    preferred start (S0, scale 1) when it converged with T and AGREE passing, else the converged, passing sub-entry
    nearest to it in |log scale| (ties to the larger scale); run.method records start_used and the entries that did
    not qualify; without any qualifying entry no package is written and the index (report.json packages) says why;
  * convergence wall_time_s rows: the evaluated job's own wall time (the driver's outcome wall_s, else the
    harness's job wall_s, read from the stored exec record) on the 'system' row, NaN on the carrier rows; the
    timings of the export host's zero-iteration rebuild are never written (S9 harden REPAIR-C, finding PORT-5:
    they were labelled timing_source 'harness'); run.method.timing_source names the source ('none' without one);
  * export_result (iesresults.adapters.iescore_result) writes the package; no file under iesresults/ is touched.
A package is written only for a verdict with validation_status PASS (ExportRefused otherwise).  Two exports of the
same verdict and entry give the same bytes apart from package.json's created_utc (iesresults' volatile write time),
which export_package(created_utc=...) can pin.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Mapping, Optional

import numpy as np

ADAPTER = "s9-repro"
S9_TIGHT_THERMAL = dict(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000, stall_outer=400)

# package name -> matrix entry of a paper (Liu: the fig13 spec binds the decomposed series to the default package
# 'main' and the integrated series to 'integrated' [paperflow/plot/examples/liu2016_barry/*.figspec.json]).  An entry
# with a registered sweep (ies.abc1.tight: x0 scales 0.5, 1, 2, 5) is resolved by the transfer registration's
# start_selection (S9 harden round 2, Q4)
EXPORTS = {
    "liu2016_barry": {"original": {"main": "dec.island.tight", "integrated": "int.island.tight"},
                      "ies134": {"ies134_abc1_integrated": "ies.abc1.tight"}},
}
TRANSFER_FILE = "ies134_transfer.yaml"

HISTORY_QUANTITIES = {
    # quantity: (unit, zh, en)
    "max_power_mismatch_MW": ("MW", "该次迭代处可信重算的最大功率不平衡量（电网节点 MVA、热网节点热功率、耦合功率三者之最大）",
                              "largest trusted power mismatch at the iterate (electric nodal MVA, heat nodal power, "
                              "coupling power)"),
    "electric_mismatch_MVA": ("MVA", "该次迭代处可信重算的电网节点功率不平衡量最大模值",
                              "largest trusted electric nodal power mismatch at the iterate"),
    "heat_power_mismatch_MW": ("MW", "该次迭代处可信重算的热网节点热功率不平衡量最大值",
                               "largest trusted heat nodal power mismatch at the iterate"),
    "heat_continuity_kg_s": ("kg/s", "该次迭代处可信重算的热网节点流量连续性残差最大值",
                             "largest trusted heat continuity residual at the iterate"),
    "loop_law_rel": ("-", "该次迭代处可信重算的热网环路压降相对残差最大值",
                     "largest trusted relative heat loop pressure residual at the iterate"),
    "temperature_mismatch_K": ("K", "该次迭代处可信重算的供回水温度与混合方程残差最大值",
                               "largest trusted supply / return temperature and mixing residual at the iterate"),
    "coupling_mismatch": ("MW", "该次迭代处可信重算的耦合残差（一体化：耦合方程残差；分解法：|x_k - G(x_k)| 的最大值）",
                          "trusted coupling residual at the iterate (integrated: coupling equations; decomposed: "
                          "max |x_k - G(x_k)| over the trusted outer map)"),
    "step_inf": ("-", "该次迭代的步长无穷范数（候选的未知量，混合单位）",
                 "infinity norm of the step to this iterate (the candidate's unknowns, mixed units)"),
    "P_slack_iterate": ("MW", "该外层迭代的电网平衡机组有功（候选迭代点，已由回放核对）",
                        "electric-slack unit active power at the outer iterate (the candidate's iterate, verified "
                        "by replay)"),
    "Phi_slack_iterate": ("MW", "该外层迭代的热网平衡机组热功率（候选迭代点，已由回放核对）",
                          "heat-slack unit heat power at the outer iterate (the candidate's iterate, verified by "
                          "replay)"),
}
ROW_MAP = {"electric_MVA": "electric_mismatch_MVA", "heat_power_MW": "heat_power_mismatch_MW",
           "heat_continuity_kg_s": "heat_continuity_kg_s", "heat_loop_rel": "loop_law_rel",
           "heat_temperature_K": "temperature_mismatch_K", "coupling_MW": "coupling_mismatch"}


class ExportRefused(RuntimeError):
    """The verdict does not allow a package (validation_status is not PASS) or the inputs do not verify."""


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def extra_dictionary() -> dict:
    return {("convergence_history", "system", "system", q): v for q, v in HISTORY_QUANTITIES.items()}


# ============================================================================================ the substituted system
def _profile_of(case_doc: Mapping):
    from iescore.profiles import get_profile
    car = case_doc.get("carriers") or {}
    prof = None
    for c in ("heat", "cold"):
        if car.get(c):
            prof = car[c]["profile"]
            break
    base = get_profile("corrected")
    if prof is None:
        return base.with_(name=f"corrected+{ADAPTER}")
    return base.with_(thermal_mass_factor=float(prof["thermal_mass_factor"]), load_return=prof["load_return"],
                      sink_slack_Tr=prof["sink_slack_Tr_C"], name=f"corrected+{ADAPTER}")


def unit_powers(case_doc: Mapping, state, pack=None) -> dict:
    """{uid: {P_MW, Phi_MW}} of the coupling units at the state: the state's own coupling map when it names every
    unit, else the pack's coupling_powers(case_doc, state) (trusted, from the carriers)."""
    units = [str(u["id"]) for u in ((case_doc.get("carriers") or {}).get("coupling") or [])]
    if not units:
        return {}
    have = dict(getattr(state, "coupling", None) or {})
    if all(u in have for u in units):
        return {u: dict(have[u]) for u in units}
    fn = None
    if pack is not None:
        fn = pack.extra("coupling_powers") if hasattr(pack, "extra") else getattr(pack, "coupling_powers", None)
    if fn is None:
        raise ExportRefused("the state has no coupling map and the pack gives no coupling_powers")
    return {str(k): dict(v) for k, v in fn(case_doc, state).items()}


def networks_at(case_doc: Mapping, powers: Mapping) -> dict:
    """iescore networks of the case with the coupling units' inputs set from `powers` (the carriers.py convention:
    the unit at a carrier's slack is an output; every other port is an input: heat phi -= Phi_MW, electric Pg =
    P_MW)."""
    from iescore import electric as E
    from ..problems import netdoc
    car = case_doc.get("carriers") or {}
    out = {"heat": None, "electric": None, "node_ids": [], "pipe_ids": [], "bus_ids": []}
    units = list(car.get("coupling") or [])
    if car.get("heat"):
        net = netdoc.thermal_net(car["heat"], "heat")
        nodes, pipes = netdoc.node_ids_of(car["heat"]), netdoc.pipe_ids_of(car["heat"])
        phi = np.array(net.phi, dtype=float)
        for u in units:
            if u.get("heat_node") is None:
                continue
            i = nodes.index(str(u["heat_node"]))
            if i == int(net.slack):
                continue
            phi[i] -= float(powers[str(u["id"])]["Phi_MW"])
        import dataclasses
        out.update(heat=dataclasses.replace(net, phi=phi), node_ids=nodes, pipe_ids=pipes)
    if car.get("electric"):
        net = netdoc.electric_net(car["electric"])
        bus_ids = [str(b) for b in car["electric"]["bus_ids"]]
        ref = {int(i) for i in E.bus_types(net)[0]}
        gen = np.array(net.gen, dtype=float)
        gen_ids = netdoc.gen_ids_of(car["electric"])
        for u in units:
            if u.get("bus") is None:
                continue
            bi = bus_ids.index(str(u["bus"]))
            if bi in ref:
                continue
            if u.get("gen") is not None:
                rows = [gen_ids.index(str(u["gen"]))]
            else:
                rows = [int(r) for r in net.gen_rows_at(int(net.bus[bi, 0])) if net.gen[r, 7] > 0]
            if len(rows) != 1:
                raise ExportRefused(f"unit {u['id']}: {len(rows)} in-service generators at bus {u['bus']}")
            gen[rows[0], E.PG] = float(powers[str(u["id"])]["P_MW"])
        out.update(electric=E.ElectricNet(net.baseMVA, net.bus, gen, net.branch, list(net.bus_labels),
                                          list(net.branch_labels), list(net.gen_labels)), bus_ids=bus_ids)
    return out


def substituted_system(case_doc: Mapping, state, *, pack=None) -> tuple:
    """(iescore SystemResult, info) of the case at the candidate's state: solve_system on the case networks with the
    candidate's coupling powers, then the electric and heat results replaced by zero-iteration rebuilds at the
    state.  info: {unit_powers, electric_rebuild, heat_check, deviation_vs_trusted_solve}."""
    from iescore import thermal as T
    from iescore.system import MultiEnergyCase, SolveOptions, solve_system
    from ..problems import state_maps as SM
    powers = unit_powers(case_doc, state, pack)
    nets = networks_at(case_doc, powers)
    meta = {"status": "s9-repro", "case_id": case_doc.get("case_id")}
    gl = list(nets["electric"].gen_labels) if nets["electric"] is not None else []
    case = MultiEnergyCase(name=str(case_doc.get("case_id")), electric=nets["electric"], heat=nets["heat"],
                           meta=meta, gen_labels=gl)
    opts = SolveOptions(thermal=T.ThermalOptions(**S9_TIGHT_THERMAL))
    res = solve_system(case, _profile_of(case_doc), opts)
    info = {"unit_powers": powers}
    if nets["electric"] is not None and getattr(state, "electric", None) is not None:
        net = res.electric_net if res.electric_net is not None else nets["electric"]
        reb, diag = SM.rebuild_electric(net, state, nets["bus_ids"])
        info["electric_rebuild"] = {k: (float(v) if isinstance(v, (int, float, np.floating)) else v)
                                    for k, v in diag.items()}
        dv = float(np.max(np.abs(np.asarray(reb.Vm) - np.asarray(res.electric.Vm)))) if res.electric is not None \
            else math.nan
        info["electric_dVm_vs_trusted_solve"] = dv
        res.electric = reb
    if nets["heat"] is not None and getattr(state, "heat", None) is not None:
        net = res.heat_net if res.heat_net is not None else nets["heat"]
        p = state.heat.values.get("p") if hasattr(state.heat, "values") else None
        no_p = p is None or not np.any(np.isfinite(np.asarray(p, float)))
        reb, chk = SM.rebuild_thermal(net, state.heat, nets["node_ids"], nets["pipe_ids"], pressure_from_flows=no_p)
        info["heat_check"] = {k: (float(v) if isinstance(v, (int, float, np.floating)) and not isinstance(v, bool)
                                  else v) for k, v in chk.items() if not isinstance(v, (list, dict, np.ndarray))}
        if res.heat is not None:
            info["heat_dm_vs_trusted_solve_kg_s"] = float(np.nanmax(np.abs(np.asarray(reb.m) - np.asarray(res.heat.m))))
        res.heat = reb
    res.flags.setdefault("s9", {})["substituted"] = True
    return res, info


# ============================================================================================ history
def _finite(v) -> bool:
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _cand_kw(pack, trace, outcome: Optional[Mapping]) -> dict:
    """The candidate's own pair (returned x, outcome.state) for pack.state_of (S9 harden round 3, MATH-2: the
    temperature basis of a Kelvin or T - Ta formulation is inferred from it, as the evaluator does), when the hook takes
    it."""
    import inspect
    from .. import api
    st = None
    try:
        if (outcome or {}).get("state"):
            st = api.CanonicalState.from_json(outcome["state"])
    except Exception:  # noqa: BLE001 - the naming convention then applies
        st = None
    if st is None or not pack.has("state_of"):
        return {}
    try:
        params = inspect.signature(pack.state_of).parameters
    except (TypeError, ValueError):
        return {}
    x_out = trace.x_out if trace.x_out is not None else (np.asarray(trace.X)[-1] if np.asarray(trace.X).size else None)
    kw = {}
    if "cand_state" in params:
        kw["cand_state"] = st
    if "cand_x" in params and x_out is not None:
        kw["cand_x"] = np.asarray(x_out, dtype=float)
    return kw


def history_rows(pack, kind: str, case_doc: Mapping, job: Mapping, trace, *, component_id: Optional[str] = None,
                 outcome: Optional[Mapping] = None) -> tuple:
    """(convergence_history rows, history info) recomputed by trusted code from the candidate's iterates.
    Rows: ('system', 1, k, quantity, unit, value, flag).  outcome: the entry's stored outcome (its own state fixes the
    temperature basis of every iterate's map, S9 harden round 3, MATH-2)."""
    from .. import api
    X = np.asarray(trace.X, dtype=float)
    rows = []

    def add(k, q, v):
        unit = HISTORY_QUANTITIES[q][0]
        fv = float(v) if _finite(v) else math.nan
        rows.append(("system", 1, int(k), q, unit, fv, "" if math.isfinite(fv) else "not_applicable"))
    cid = component_id or job["component"]["id"]
    if kind == "coordinator":
        fpp = pack.coordinator_map(case_doc, job)
        layout = api.Layout.from_json(job["coupling"]["layout"])
        names = list(layout.names)
        qn = []
        for nm in names:
            p = api.parse_canonical_name(nm)
            fld = p[1] if p else ""
            qn.append("P_slack_iterate" if fld == "P_MW" else ("Phi_slack_iterate" if fld == "Phi_MW" else None))
        for k in range(X.shape[0]):
            try:
                r = np.asarray(fpp.residual(X[k]), dtype=float)
                add(k, "coupling_mismatch", float(np.max(np.abs(r))))
            except Exception:  # noqa: BLE001 - a point the trusted map cannot evaluate is recorded, not dropped
                add(k, "coupling_mismatch", math.nan)
            for i, q in enumerate(qn):
                if q is not None and qn.count(q) == 1:
                    add(k, q, X[k, i])
        method = ("s9 trace replay: the candidate's outer iterates (verified by the binding F2 replay) and "
                  "|x_k - G(x_k)|_inf over the trusted outer map G (pack.coordinator_map, trusted carrier solves)")
    else:
        layout = api.Layout.from_json(trace.meta["layout"])
        kw = _cand_kw(pack, trace, outcome)
        for k in range(X.shape[0]):
            try:
                st = pack.state_of(cid, case_doc, layout, X[k], **kw)
                rr = pack.residual_rows(case_doc, st)
            except Exception:  # noqa: BLE001
                rr = {}
            pw = [rr.get(r) for r in ("electric_MVA", "heat_power_MW", "coupling_MW") if _finite(rr.get(r))]
            add(k, "max_power_mismatch_MW", max(pw) if pw else math.nan)
            for r, q in ROW_MAP.items():
                if r in rr:
                    add(k, q, rr[r])
            if k >= 1:
                add(k, "step_inf", float(np.max(np.abs(X[k] - X[k - 1]))))
        method = ("s9 trace replay: trusted residual rows (pack.residual_rows) of the state at each of the candidate's "
                  "Newton iterates (pack.state_of), iterates verified by the binding F2 replay")
    info = {"captured": True, "method": method, "carriers": ["system"], "source": "derived",
            "recomputed_by": "paperflow.repro.export (trusted)"}
    return rows, info


# ============================================================================================ one package
def method_record(*, verdict: Mapping, verdict_bytes: bytes, entry: Mapping, component: str, kind: str,
                  target: str, timing_source: str = "none", extra: Optional[Mapping] = None) -> dict:
    """run.method of a package.  candidate_digest: the frozen round's identity (sha256(SHA256SUMS), FREEZE.json);
    tree_sha256: the evaluator's tree digest when the verdict carries it (S9 harden round 2, Q6).  extra: e.g.
    start_used / not_used of a sweep entry (select_sweep_entry)."""
    rec = {"paper_id": verdict["paper_id"], "run_id": verdict["run_id"], "round": verdict["round"], "target": target,
           "entry": entry["id"], "state": entry["state"], "stop": entry.get("stop"), "component": component,
           "kind": kind, "card_sha256": verdict["card_sha256"], "candidate_digest": verdict["candidate_digest"],
           "tree_sha256": verdict.get("tree_digest"),
           "ledger_sha256": verdict["ledger_sha256"], "assumption_set": verdict["assumption_set"],
           "policy_sha256": verdict["policy_sha256"], "kit_sha256": verdict["kit_sha256"],
           "evaluator_sha256": verdict["evaluator_sha256"], "verdict_sha256": _sha(verdict_bytes),
           "validation_status": verdict["validation_status"], "conclusion": verdict["conclusion"],
           "qualifier": verdict.get("qualifier"), "timing_source": timing_source}
    for k, v in (extra or {}).items():
        if k not in rec:
            rec[k] = v
    return rec


def job_timing(outcome: Optional[Mapping] = None, job_wall_s=None) -> tuple:
    """(res.timing dict, timing_source) of the evaluated job: the driver's outcome wall_s (the job's own solve), else
    the harness's job wall_s; ({}, 'none') without either.  Only the 'system' total is known; carrier rows stay NaN."""
    w = (outcome or {}).get("wall_s")
    if _finite(w) and float(w) >= 0:
        return {"total_s": float(w)}, "harness:outcome.wall_s"
    if _finite(job_wall_s) and float(job_wall_s) > 0:
        return {"total_s": float(job_wall_s)}, "harness:job_wall_s"
    return {}, "none"


def export_package(out_dir, *, verdict: Mapping, verdict_bytes: bytes, entry: Mapping, component: str, kind: str,
                   case_doc: Mapping, state, history, history_info: Mapping, pack, target: str = "original",
                   label: Optional[str] = None, overwrite: bool = False, extra_meta: Optional[Mapping] = None,
                   outcome: Optional[Mapping] = None, job_wall_s=None, created_utc: Optional[str] = None,
                   method_extra: Optional[Mapping] = None) -> Path:
    """Write one package (export_result on the substituted SystemResult); returns package.json.  outcome / job_wall_s:
    the evaluated job's outcome.json and harness wall time (job_timing); created_utc pins package.json's write time
    (default: now, iesresults' volatile field); method_extra: extra run.method fields (method_record extra)."""
    if verdict.get("validation_status") != "PASS":
        raise ExportRefused(f"verdict validation_status {verdict.get('validation_status')!r}: packages of failing "
                            "verdicts are refused")
    from iesresults.adapters import iescore_result as IR
    res, info = substituted_system(case_doc, state, pack=pack)
    timing, tsrc = job_timing(outcome, job_wall_s)
    res.timing = timing                  # never the export host's rebuild timings (PORT-5)
    method = method_record(verdict=verdict, verdict_bytes=verdict_bytes, entry=entry, component=component, kind=kind,
                           target=target, timing_source=tsrc, extra=method_extra)
    meta = {"s9.method": json.dumps(method, sort_keys=True), "s9.case_id": str(case_doc.get("case_id")),
            "s9.substitution": json.dumps(info, sort_keys=True, default=str)}
    meta.update(extra_meta or {})
    run_extra = {"method": method, "adapter": ADAPTER}
    if created_utc:
        run_extra["created_utc"] = str(created_utc)        # the writer pops it into package.json
    p = IR.export_result(res, out_dir, label=label or f"{verdict['paper_id']}/{entry['id']}", overwrite=overwrite,
                         history_rows=list(history), history_info=dict(history_info),
                         run_extra=run_extra, extra_meta=meta, extra_dictionary=extra_dictionary())
    return Path(p)


def validate_package(path) -> dict:
    """iesresults' own validator ({ok, errors, warnings}); `python -m iesresults validate` does the same."""
    from iesresults.validate import validate_package as V
    rep = V(Path(path).parent if Path(path).name == "package.json" else path)
    errs = [str(e) for e in getattr(rep, "errors", [])]
    return {"ok": not errs and bool(getattr(rep, "ok", not errs)), "errors": errs[:20],
            "warnings": [str(w) for w in getattr(rep, "warnings", [])][:20]}


def package_sha256(pkg_json) -> str:
    return _sha(Path(pkg_json).read_bytes())


# ============================================================================================ a run's packages
def entry_state(pack, kind: str, case_doc: Mapping, job: Mapping, trace, outcome: Optional[Mapping] = None):
    """The trusted CanonicalState of an entry's returned x (the same maps the evaluator used; the stored outcome's own
    state fixes a formulation's temperature basis, S9 harden round 3, MATH-2)."""
    from .. import api
    cid = job["component"]["id"]
    if kind == "coordinator":
        return pack.coordinator_state(case_doc, job, trace.x_out)
    if kind == "iteration_scheme":
        prob = pack.problem(job["problem"]["family"], case_doc, job["problem"].get("options") or {})
        return prob.to_canonical(trace.x_out)
    layout = api.Layout.from_json(trace.meta["layout"])
    return pack.state_of(cid, case_doc, layout, trace.x_out, **_cand_kw(pack, trace, outcome))


def entry_failures(verdict: Mapping, entry_id: str) -> list:
    """Binding checks of one entry that failed (a package is written only for an entry without any)."""
    return [c["id"] for c in verdict.get("checks") or [] if c.get("entry") == entry_id and c.get("binding")
            and c.get("status") == "FAIL"]


def start_selection(paper_id: str, package: str, sweep_entry: str) -> Optional[dict]:
    """The registered start selection of a sweep package (papers/<paper_id>/ies134_transfer.yaml exports.
    start_selection, a list of {package, sweep_entry, preferred, requires, tie, ...}); None when not registered."""
    import yaml
    p = Path(__file__).resolve().parents[1] / "papers" / paper_id / TRANSFER_FILE
    if not p.is_file():
        return None
    doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    for r in ((doc.get("exports") or {}).get("start_selection") or []):
        if isinstance(r, Mapping) and r.get("package") == package and r.get("sweep_entry") == sweep_entry:
            return dict(r)
    return None


def _entry_status(verdict: Mapping, eid: str) -> dict:
    """{T, AGREE, binding_failures} of one entry in a verdict: T 'PASS' when some T row passed and none failed."""
    t = [c["status"] for c in verdict.get("checks") or [] if c.get("entry") == eid
         and (c["id"] == "T" or str(c["id"]).startswith("T."))]
    t_st = "FAIL" if "FAIL" in t else ("PASS" if "PASS" in t else (t[0] if t else "MISSING"))
    ag = [c["status"] for c in verdict.get("checks") or [] if c.get("entry") == eid and c["id"] == "AGREE"]
    ag_st = "FAIL" if "FAIL" in ag else (ag[0] if ag else "MISSING")
    return {"T": t_st, "AGREE": ag_st, "binding_failures": entry_failures(verdict, eid)}


def select_sweep_entry(verdict: Mapping, sweep: Mapping, rule: Mapping, outcomes: Mapping) -> tuple:
    """(chosen sub-entry id or None, selection record) of a package on a sweep entry (S9 harden round 2, Q4).
    sweep: the policy matrix entry ({id, sweep {axis, values}}); outcomes: {sub-entry id: stored outcome dict or None}.
    A sub-entry qualifies when its stored outcome converged, its T rows passed (some PASS, no FAIL), its AGREE passed
    and it has no binding failure.  The preferred value (rule 'preferred', default 1.0: S0) wins when it qualifies;
    else the qualifying value nearest to it in |log(value / preferred)|, ties to the larger value (rule 'tie'
    'larger').  The record: {rule, preferred_entry, start_used | None, not_used [{entry, value, reason}]}."""
    base = sweep["id"]
    sw = sweep.get("sweep") or {}
    values = [float(v) for v in sw.get("values") or []]
    pref = float(rule.get("preferred", 1.0))
    qual, not_used = [], []
    pref_id = None
    for i, val in enumerate(values):
        sid = f"{base}.s{i}"[:64]
        if val == pref:
            pref_id = sid
        o = outcomes.get(sid)
        st = _entry_status(verdict, sid)
        why = None
        if o is None:
            why = "did not run (no stored output)"
        elif o.get("converged") is not True:
            why = f"did not converge ({o.get('stop_reason')}, {o.get('iterations')} iterations)"
        elif st["binding_failures"]:
            why = f"failed binding checks {st['binding_failures'][:5]}"
        elif st["T"] != "PASS" or st["AGREE"] != "PASS":
            why = f"T {st['T']}, AGREE {st['AGREE']}"
        if why is None:
            qual.append((val, sid))
        else:
            not_used.append({"entry": sid, "value": val, "converged": bool(o and o.get("converged") is True),
                             "stop_reason": (o or {}).get("stop_reason"), "reason": why})
    rec = {"rule": {k: rule.get(k) for k in ("sweep_entry", "preferred", "requires", "tie", "axis") if k in rule},
           "axis": sw.get("axis"), "preferred_entry": pref_id, "start_used": None, "not_used": not_used}
    if not qual:
        return None, rec
    larger = str(rule.get("tie", "larger")) != "smaller"
    chosen = [q for q in qual if q[0] == pref] or sorted(
        qual, key=lambda q: (abs(math.log(q[0] / pref)) if q[0] > 0 and pref > 0 else math.inf,
                             -q[0] if larger else q[0]))
    val, sid = chosen[0]
    rec["start_used"] = {"entry": sid, "value": val, "x0_rule": f"scaled:{val:g}" if sw.get("axis") == "x0_scale"
                         else None, "preferred": sid == pref_id}
    return sid, rec


STORED_BASE_INPUTS = ("job.json", "case.json", "points.npz", "state.json")


def stored_spec(ind: Path, name: str):
    """(JobSpec, job, case bytes) of a stored job rebuilt from its inputs dir eval/<r>/inputs/<name>/: job.json,
    case.json and every further input file the job ran on (points.npz, state.json, and x0.npy for a job x0_vector,
    e.g. an x0_scale sweep sub-entry since S9 harden round 3), so that StoredExecutor's input hash check matches.
    S9 harden round 2 FINAL2: export rebuilt sweep sub-entries without x0.npy and stopped with StoredJobMissing."""
    from ..eval import execute as EX
    ind = Path(ind)
    job = json.loads((ind / "job.json").read_text(encoding="utf-8"))
    cb = (ind / "case.json").read_bytes()
    probe = (ind / "points.npz").read_bytes() if (ind / "points.npz").is_file() else None
    state = json.loads((ind / "state.json").read_text(encoding="utf-8")) if (ind / "state.json").is_file() else None
    files = {q.name: q.read_bytes() for q in sorted(ind.iterdir())
             if q.is_file() and q.name not in STORED_BASE_INPUTS} or None
    return EX.JobSpec(name, job, cb, None, probe=probe, state=state, files=files), job, cb


def export_run(run, out_root, *, overwrite: bool = False, names: Optional[Mapping] = None) -> list:
    """Packages of a run (result/verdict.json for the original target, result/ies134/verdict.json for IES134):
    one per registered name (EXPORTS[paper][target]); each validated with iesresults' validator.  Returns the index
    records [{name, target, entry, path, package_sha256, verdict_sha256, valid, errors, refused}] and writes
    <out_root>/index.json."""
    import yaml
    from ..eval import execute as EX
    from ..eval import pack as PK
    from ..runner import task as T
    run = T.as_run(run)
    pid = run.paper_id
    out_root = Path(out_root)
    pol = yaml.safe_load((Path(__file__).resolve().parents[1] / "papers" / pid / "policy.yaml").read_text(
        encoding="utf-8"))
    matrix = {e["id"]: e for e in pol.get("matrix") or []}
    pack = PK.load_pack(pid)
    sel = run.result / "selected.json"
    k = json.loads(sel.read_text(encoding="utf-8")).get("selected") if sel.is_file() else None
    targets = [("original", run.result / "verdict.json", run.eval / f"r{k}" if k is not None else None),
               ("ies134", run.result / "ies134" / "verdict.json", run.eval / "ies134")]
    reg = names or EXPORTS.get(pid, {})
    recs = []
    for target, vp, ev_dir in targets:
        if not vp.is_file() or ev_dir is None:
            continue
        vb = vp.read_bytes()
        v = json.loads(vb.decode("utf-8"))
        stored = EX.StoredExecutor(ev_dir)
        for name, eid in sorted((reg.get(target) or {}).items()):
            rec = {"name": name, "target": target, "entry": eid, "path": None, "package_sha256": None,
                   "verdict_sha256": _sha(vb), "valid": False, "errors": [], "refused": None}
            recs.append(rec)
            if v.get("validation_status") != "PASS":
                rec["refused"] = f"verdict validation_status {v.get('validation_status')}"
                continue
            method_extra = None
            if (matrix.get(eid) or {}).get("sweep"):
                rule = start_selection(pid, name, eid)
                if rule is None:
                    rec["refused"] = f"entry {eid} is a sweep and no start_selection is registered for {name}"
                    continue
                outs = {}
                for i in range(len(matrix[eid]["sweep"].get("values") or [])):
                    sid = f"{eid}.s{i}"[:64]
                    sd = ev_dir / "inputs" / sid
                    if (sd / "job.json").is_file():
                        rs = stored.run(stored_spec(sd, sid)[0])
                        outs[sid] = None if rs.integrity else (rs.outcome or {})
                chosen, sel = select_sweep_entry(v, matrix[eid], rule, outs)
                rec["start_selection"] = sel
                if chosen is None:
                    rec["refused"] = (f"no entry of the sweep {eid} converged with T and AGREE passing: "
                                      + "; ".join(f"{u['entry']} ({u['value']:g}) {u['reason']}"
                                                  for u in sel["not_used"]))[:600]
                    continue
                eid = chosen
                rec["entry"] = eid
                method_extra = {"start_used": sel["start_used"], "starts_not_used": sel["not_used"],
                                "start_rule": sel["rule"]}
            fails = entry_failures(v, eid)
            if fails:
                rec["refused"] = f"entry {eid} failed binding checks {fails[:5]}"
                continue
            ind = ev_dir / "inputs" / eid
            if not (ind / "job.json").is_file():
                rec["refused"] = f"entry {eid} did not run"
                continue
            spec, job, cb = stored_spec(ind, eid)
            r = stored.run(spec)
            if r.integrity or r.trace is None or not (r.outcome or {}).get("converged"):
                rec["refused"] = f"entry {eid}: no converged, hash-verified output"
                continue
            case_doc = json.loads(cb.decode("utf-8"))
            kind = job["component"]["kind"]
            entry = matrix.get(eid) or matrix.get(eid.rsplit(".s", 1)[0]) or {"id": eid, "state": None}
            entry = dict(entry, id=eid)
            state = entry_state(pack, kind, case_doc, job, r.trace, outcome=r.outcome)
            hist, hinfo = history_rows(pack, kind, case_doc, job, r.trace, outcome=r.outcome)
            try:
                pj = export_package(out_root / name, verdict=v, verdict_bytes=vb, entry=entry,
                                    component=job["component"]["id"], kind=kind, case_doc=case_doc, state=state,
                                    history=hist, history_info=hinfo, pack=pack, target=target, overwrite=overwrite,
                                    outcome=r.outcome, job_wall_s=getattr(r, "wall_s", None),
                                    method_extra=method_extra)
            except Exception as e:  # noqa: BLE001 - recorded in the index; the CLI reports the failure
                rec["errors"] = [f"{type(e).__name__}: {e}"[:300]]
                continue
            val = validate_package(pj)
            try:
                rel = pj.relative_to(run.path).as_posix()
            except ValueError:
                rel = str(pj)
            rec.update(path=rel, package_sha256=package_sha256(pj), valid=val["ok"], errors=val["errors"])
    out_root.mkdir(parents=True, exist_ok=True)
    idx = {"schema": "ai4r-s9-packages/1", "run_id": run.run_id, "paper_id": pid, "adapter": ADAPTER,
           "packages": recs,
           "s10_request": "S10 owner: map residual_per_iteration 'system' alternatives of adapter 's9-repro' "
                          "(max_power_mismatch_MW for the 'integrated' package, coupling_mismatch for 'main'); "
                          "render with python -m paperflow.plot render <figspec> --package <main> "
                          "--package integrated=<integrated>"}
    (out_root / "index.json").write_text(json.dumps(idx, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return recs


__all__ = ["ADAPTER", "EXPORTS", "HISTORY_QUANTITIES", "ExportRefused", "extra_dictionary", "unit_powers",
           "networks_at", "substituted_system", "history_rows", "method_record", "job_timing", "export_package",
           "validate_package", "package_sha256", "entry_state", "entry_failures", "start_selection",
           "select_sweep_entry", "export_run"]
