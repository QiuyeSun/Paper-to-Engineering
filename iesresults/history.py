"""Opt-in capture of per-iteration convergence histories of an iescore solve (table ``convergence_history``).

iescore keeps only the final iteration count and residual of each solver call.  This module records the history
without changing iescore: inside :func:`capture` it wraps three of the engine's own functions for the duration of one
solve and restores them afterwards (the default path never enters it, so default outputs are unchanged):

  electric  ``iescore.electric.newton_pf``: after the real call returns, the same Newton iteration is replayed from
            the same start, one iteration per call (``newton_pf(..., tol=-1, max_it=1)`` restarted from the previous
            iterate: the iteration state is the bus voltage vector only, so the replay is bitwise the engine's
            trajectory; checked against the returned voltages).  Rows per iteration k (k = 0 is the start):
            mismatch_inf (p.u.), dV_inf (p.u., k >= 1).
  gas       ``iescore.system.solve_gas``: after the real call, ``solve_gas`` is re-run with ``max_it = k`` for
            k = 0..iterations (the loop does not depend on max_it, so each run stops exactly after k iterations of the
            real trajectory; checked against the returned flows).  Rows: residual_balance_max (m3/h), residual_law_rel,
            residual_norm (the line-search merit), df_inf (m3/h, k >= 1).
  heat/cold ``iescore.thermal.DecoupledNewtonSolver.solve`` (one stage per call: relaxation-ladder attempts, Picard
            iterations of the Reynolds-dependent friction laws and control-loop passes each start a new stage) with
            observation of its ``_hydraulic`` and ``_withdrawals`` calls.  Rows per outer iteration k >= 1:
            dq_inf (kg/s, the fixed-point residual over the active non-slack nodes), dT_inf (K),
            hydraulic_newton_iterations; iteration 0 holds the stage settings stage_anderson and stage_relax.
            The optional 'unified' solver (RQ-A M3) is not observed (declared in package.json history).

``stage`` numbers the solver calls of one carrier within one step (1, 2, ...).  Replays cost extra solver work
(electric and gas: about iterations^2 / 2 Newton steps), so the capture is meant for convergence studies, not for
year-long series.
"""
from __future__ import annotations

import contextlib
import dataclasses
import math

METHOD = ("replay of the engine's own iteration functions inside one solve, no engine change: electric newton_pf "
          "restarted one iteration at a time from the same start; gas solve_gas re-run with max_it = 0..n; heat / "
          "cold: observation of the decoupled outer loop (_hydraulic / _withdrawals calls per DecoupledNewtonSolver."
          "solve call); unified thermal solver not observed")


class HistoryRecorder:
    def __init__(self):
        self.rows = []                      # (carrier, stage, iteration, quantity, unit, value, flag)
        self.stages = {"electric": 0, "gas": 0, "heat": 0, "cold": 0}
        self.inexact = 0                    # replays that did not reproduce the returned state bitwise
        self.carriers = set()
        self._att = None                    # the thermal attempt being observed

    def next_stage(self, carrier: str) -> int:
        self.stages[carrier] += 1
        self.carriers.add(carrier)
        return self.stages[carrier]

    def add(self, carrier, stage, it, q, unit, v):
        try:
            fv = float(v)
        except (TypeError, ValueError):
            fv = math.nan
        self.rows.append((carrier, stage, int(it), q, unit, fv, "" if math.isfinite(fv) else "nonfinite"))

    def info(self, captured: bool = True) -> dict:
        return {"captured": captured, "method": METHOD, "carriers": sorted(self.carriers),
                "stages": {k: v for k, v in self.stages.items() if v}, "inexact_replays": self.inexact,
                "not_observed": ["thermal solver 'unified' (RQ-A M3)"]}

    def take(self) -> list:
        rows, self.rows = self.rows, []
        self.stages = {k: 0 for k in self.stages}
        return rows


@contextlib.contextmanager
def capture(rec: HistoryRecorder):
    """Record the iterations of every electric / gas / decoupled heat-cold solver call made inside the block."""
    import numpy as np
    from iescore import electric, system, thermal

    orig_npf, orig_gas = electric.newton_pf, system.solve_gas
    orig_solve = thermal.DecoupledNewtonSolver.solve
    orig_hyd, orig_wd = thermal._hydraulic, thermal._withdrawals

    def newton_pf(Ybus, Sbus, V0, ref, pv, pq, tol, max_it):
        out = orig_npf(Ybus, Sbus, V0, ref, pv, pq, tol, max_it)
        st = rec.next_stage("electric")
        V = np.asarray(V0).astype(complex).copy()
        F0 = orig_npf(Ybus, Sbus, V, ref, pv, pq, -1.0, 0)[3]
        rec.add("electric", st, 0, "mismatch_inf", "p.u.", F0)
        for k in range(1, int(out[2]) + 1):
            Vn, _c, _it, Fk = orig_npf(Ybus, Sbus, V, ref, pv, pq, -1.0, 1)
            rec.add("electric", st, k, "mismatch_inf", "p.u.", Fk)
            rec.add("electric", st, k, "dV_inf", "p.u.", float(np.max(np.abs(Vn - V))) if V.size else 0.0)
            V = Vn
        if not np.array_equal(V, out[0]):
            rec.inexact += 1
        return out

    def solve_gas(net, opts=None, f0=None):
        from iescore.gas import GasOptions
        out = orig_gas(net, opts, f0)
        st = rec.next_stage("gas")
        o = opts or GasOptions()
        pi_s = (net.P_slack + net.p_offset) ** 2
        scale_f = max(1.0, float(np.abs(net.load).sum() + np.abs(net.supply).sum()))
        prev = None
        for k in range(0, int(out.iterations) + 1):
            r = orig_gas(net, dataclasses.replace(o, max_it=k), f0)
            rec.add("gas", st, k, "residual_balance_max", "m3/h", r.max_balance)
            rec.add("gas", st, k, "residual_law_rel", "-", r.max_law_kpa2 / pi_s)
            rec.add("gas", st, k, "residual_norm", "-", max(r.max_balance / scale_f, r.max_law_kpa2 / pi_s))
            if prev is not None:
                rec.add("gas", st, k, "df_inf", "m3/h", float(np.max(np.abs(r.f - prev))) if r.f.size else 0.0)
            prev = r.f
        if prev is None or not np.array_equal(prev, out.f):
            rec.inexact += 1
        return out

    def solve(self, net, opts=None, warm=None):
        carrier = "cold" if str(getattr(net, "mode", "")).startswith("cool") else "heat"
        o = opts or thermal.ThermalOptions()
        st = rec.next_stage(carrier)
        rec.add(carrier, st, 0, "stage_anderson", "-", o.anderson)
        rec.add(carrier, st, 0, "stage_relax", "-", o.relax)
        saved = rec._att
        rec._att = {"carrier": carrier, "stage": st, "k": 0, "armed": None, "th": None}
        try:
            return orig_solve(self, net, opts, warm)
        finally:
            rec._att = saved

    def _hydraulic(net, nodes, pipes, slack_pos, q_a, K, opts, warm_m=None, warm_p=None):
        out = orig_hyd(net, nodes, pipes, slack_pos, q_a, K, opts, warm_m, warm_p)
        a = rec._att
        if a is not None:
            a["k"] += 1
            rec.add(a["carrier"], a["stage"], a["k"], "hydraulic_newton_iterations", "-", out[3])
            a["armed"] = (np.asarray(q_a, float).copy(), np.asarray(nodes), int(slack_pos)) if out[4] else None
        return out

    def _withdrawals(net, roles, th_s, th_r):
        q = orig_wd(net, roles, th_s, th_r)
        a = rec._att
        if a is not None:
            if a["th"] is None:                                  # the initial withdrawals of the attempt
                a["th"] = (np.asarray(th_s, float).copy(), np.asarray(th_r, float).copy())
            elif a["armed"] is not None:                         # the withdrawals of outer iteration k
                q_a, nodes, slack_pos = a["armed"]
                qn = np.asarray(q, float)[nodes].copy()
                qn[slack_pos] = 0.0
                d = np.nan_to_num(qn - q_a, nan=np.inf)
                ts0, tr0 = a["th"]
                ts1, tr1 = np.asarray(th_s, float), np.asarray(th_r, float)
                dT = max(np.nanmax(np.abs(ts1 - ts0), initial=0.0), np.nanmax(np.abs(tr1 - tr0), initial=0.0))
                rec.add(a["carrier"], a["stage"], a["k"], "dq_inf", "kg/s", float(np.max(np.abs(d))) if d.size else 0.0)
                rec.add(a["carrier"], a["stage"], a["k"], "dT_inf", "K", float(dT))
                a["th"] = (ts1.copy(), tr1.copy())
                a["armed"] = None
        return q

    electric.newton_pf, system.solve_gas = newton_pf, solve_gas
    thermal.DecoupledNewtonSolver.solve = solve
    thermal._hydraulic, thermal._withdrawals = _hydraulic, _withdrawals
    try:
        yield rec
    finally:
        electric.newton_pf, system.solve_gas = orig_npf, orig_gas
        thermal.DecoupledNewtonSolver.solve = orig_solve
        thermal._hydraulic, thermal._withdrawals = orig_hyd, orig_wd


def solve_with_history(solve, *args, **kw):
    """(result, history rows, history info) of ``solve(*args, **kw)`` run inside :func:`capture`."""
    rec = HistoryRecorder()
    with capture(rec):
        res = solve(*args, **kw)
    info = rec.info()
    return res, rec.take(), info
