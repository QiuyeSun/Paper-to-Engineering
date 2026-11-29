"""T: trusted physics on the candidate's returned state, and the SILENT_* plausibility labels.

    t_checks(rows, policy, *, stop, target, ...) -> [checks 'T.<row>']
    silent_check(outcome, last_value, solve_opts, paper_rows_ok, ...) -> check 'SILENT'

rows = pack.residual_rows(case, state): {row: value} in the row's unit.  Tight runs on original cases compare each
row with its registered threshold ('T.<row>' in the policy, else the design default: electric_MVA 1e-8 MVA,
heat_continuity_kg_s 1e-9 kg/s, heat_loop_rel 1e-8, heat_temperature_K 1e-8 K, coupling_MW 1e-9 MW);
check_result_ok must be true on tight runs of original cases (elsewhere it is reported).  Paper-stop runs compare only rows registered as 'T.paper.<row>' (the paper's
tolerance in that row's unit); the tight rows are reported.  IES134 runs compare the rows the pack derives from
gates_v1 T2 with thresholds 'T.ies134.<row>'.  A row without a threshold is REPORT, never PASS.
SILENT: a claimed convergence whose trusted stop value does not meet the stop rule (or whose paper rows exceed the
paper tolerance) is SILENT_BAD_STATE, or SILENT_ITER_CAP when it was claimed at the iteration cap.
"""
from __future__ import annotations

import math
from typing import Mapping, Optional

from . import rules as RU


def _thr(policy, name):
    try:
        return RU.threshold(policy, "T", name)
    except KeyError:
        return None


def t_checks(rows: Optional[Mapping], policy: Optional[Mapping], *, stop: str, target: str, entry, state, binding,
             evidence, error: Optional[str] = None) -> list:
    if rows is None:
        return [RU.check("T", "T", "FAIL" if error else "NA", state=state, entry=entry, binding=binding,
                         label=error or "NO_STATE", evidence=evidence)]
    out = []
    for row in sorted(rows):
        v = rows[row]
        cid = f"T.{row}"
        if row == "check_result_ok":
            ok = bool(v)
            if stop != "tight" or target != "original":
                # S9 harden (LIU open issue 1): the trusted engine's check_result applies tight tolerances, so it
                # gates only tight runs on original cases; a paper-stop or IES134 state is judged by T.paper.* /
                # T.ies134.* and the flag is reported
                out.append(RU.check(cid, "T", "REPORT", state=state, entry=entry, binding=False, value=ok,
                                    threshold="true", evidence=evidence))
                continue
            out.append(RU.check(cid, "T", "PASS" if ok else "FAIL", state=state, entry=entry, binding=binding,
                                value=ok, threshold="true", label=None if ok else "CHECK_RESULT", evidence=evidence))
            continue
        if target == "ies134":
            thr = _thr(policy, f"ies134.{row}")
        elif stop == "paper":
            thr = _thr(policy, f"paper.{row}")
        else:
            thr = _thr(policy, row)
        try:
            fv = float(v)
        except (TypeError, ValueError):
            fv = math.inf
        if thr is None:
            out.append(RU.check(cid, "T", "REPORT", state=state, entry=entry, binding=False, value=fv,
                                evidence=evidence))
            continue
        ok = math.isfinite(fv) and fv <= thr
        out.append(RU.check(cid, "T", "PASS" if ok else "FAIL", state=state, entry=entry, binding=binding,
                            value=fv, threshold=thr, label=None if ok else "RESIDUAL", evidence=evidence))
    if not any(c["status"] in ("PASS", "FAIL") for c in out):
        out.append(RU.check("T", "T", "NA", state=state, entry=entry, binding=binding, label="NO_THRESHOLD",
                            evidence=evidence))
    return out


def silent_check(outcome: Optional[Mapping], last_value: Optional[float], solve_opts: Mapping, *,
                 paper_rows_ok: Optional[bool] = None, entry, state, binding, evidence, band: float = 1e-6,
                 values=None) -> dict:
    """last_value: the trusted stop-rule value at the returned x (criterion and norm of the job).  values: the
    trusted stop-rule values at every iterate; INTEG: convergence claimed at the iteration cap is SILENT_ITER_CAP
    also when the returned state meets the stop rule but an earlier iterate already did (the run kept iterating to
    the cap and then claimed convergence)."""
    if not outcome or outcome.get("converged") is not True:
        return RU.check("SILENT", "T", "NA" if not outcome else "PASS", state=state, entry=entry, binding=binding,
                        label=None if outcome else "NO_OUTCOME", evidence=evidence,
                        detail={"converged": (outcome or {}).get("converged")})
    tol, strict = float(solve_opts["tol"]), bool(solve_opts.get("strict", False))
    v = math.inf if last_value is None else float(last_value)
    lim = tol * (1.0 + band)
    met = (v < lim) if strict else (v <= lim)
    ok = met and paper_rows_ok is not False
    label = None
    it = int(outcome.get("iterations") or 0)
    if ok and values is not None and it >= int(solve_opts["max_iter"]):
        early = [k for k, x in enumerate(list(values)[:-1])
                 if x is not None and math.isfinite(float(x)) and ((float(x) < lim) if strict else (float(x) <= lim))]
        if early:
            ok, label = False, "SILENT_ITER_CAP"
    if not ok and label is None:
        label = "SILENT_ITER_CAP" if int(outcome.get("iterations") or 0) >= int(solve_opts["max_iter"]) \
            else "SILENT_BAD_STATE"
    return RU.check("SILENT", "T", "PASS" if ok else "FAIL", state=state, entry=entry, binding=binding,
                    value=v if math.isfinite(v) else "inf", threshold=tol, label=label, evidence=evidence,
                    detail={"paper_rows_ok": paper_rows_ok, "iterations": outcome.get("iterations"),
                            "max_iter": solve_opts["max_iter"]})
