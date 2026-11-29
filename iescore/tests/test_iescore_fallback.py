"""Relaxation ladder of the decoupled heat/cold outer loop: recorded explicitly in every result.

Review finding (build_python_engine): ladder use was inferred from iteration counts and misreported.  Every
ThermalResult now carries ``ladder`` (used, level, strategy, attempts); SystemResult carries
``thermal_fallback`` per carrier; sweeps write explicit columns; ``thermal_fallback=False`` measures plain M2.
The two synthetic rings below are our own test data (not IES134): the requested strategy (Anderson 4,
relax 1) overshoots there (non-finite withdrawals), and a relaxed level converges.
"""
import numpy as np
import pytest

from iescore.thermal import LADDER, ThermalNet, ThermalOptions, check_result, solve_thermal
from iescore_testkit import raw, year_npz  # noqa: F401  (pytest fixtures)

FN, TN = [0, 1, 2, 3, 1, 3], [1, 2, 3, 4, 4, 5]
RING_L1 = dict(L_m=[203.98138164286587, 2307.3799501509893, 2248.647862663046, 1794.358081337708, 1990.9980419376916,
                    1394.2834467653454],
               D_mm=[200.0, 80.0, 100.0, 125.0, 50.0, 200.0],
               U=[0.515224374535215, 0.2818176282630198, 0.5374434804278437, 0.5618729498427113, 0.5803053993043767,
                  0.5871871554186918],
               phi=[0.0, 0.0, 1.1965653064168795, 0.0, 0.5208517642546908, 0.08907514696913088])
RING_L3 = dict(L_m=[1704.9778624318428, 306.9585462445806, 1210.9732428325647, 2296.2300196543374, 1918.3617080680438,
                    1110.4607626386937],
               D_mm=[125.0, 125.0, 100.0, 150.0, 100.0, 250.0],
               U=[0.5779925057881254, 0.2935925778050049, 0.21111190472240768, 0.33518500624365677, 0.442747262764445,
                  0.17593234277004574],
               phi=[0.0, 0.0, 0.06649274382262393, 0.03199330478596485, 0.0007831848428190291, 0.0])


def ring(spec):
    return ThermalNet(fn=FN, tn=TN, slack=0, load_return="mix", **spec)


def test_requested_strategy_records_level_zero():
    n = ThermalNet(fn=FN, tn=TN, L_m=[300, 500, 400, 600, 700, 200], D_mm=[250, 150, 125, 150, 200, 100],
                   U=[0.12, 0.15, 0.2, 0.15, 0.13, 0.25], slack=0, phi=[0, 0, 1.2, 0.9, 0, 0.7], load_return="mix")
    r = solve_thermal(n)
    lad = r.ladder
    assert r.converged and lad["applicable"] and lad["enabled"] and not lad["used"] and lad["level"] == 0
    assert lad["n_attempts"] == 1 and lad["attempts"][0]["converged"] and "outer_fallback" not in r.flags


@pytest.mark.parametrize("spec,levels", [(RING_L1, {1, 2, 3}), (RING_L3, {2, 3})])
def test_ladder_level_is_recorded_not_inferred(spec, levels):
    r = solve_thermal(ring(spec))
    lad = r.ladder
    assert r.converged and lad["used"] and lad["level"] in levels
    assert lad["attempts"][0]["level"] == 0 and not lad["attempts"][0]["converged"]
    assert lad["attempts"][-1]["converged"] and lad["attempts"][-1]["level"] == lad["level"]
    assert (lad["attempts"][-1]["anderson"], lad["attempts"][-1]["relax"]) == LADDER[lad["level"] - 1]
    assert lad["outer_iterations_total"] == sum(a["outer_iterations"] for a in lad["attempts"])
    assert r.outer_iterations == lad["attempts"][-1]["outer_iterations"]      # the winner's count only
    assert f"level {lad['level']}" in r.flags["outer_fallback"]
    assert check_result(ring(spec), r)["ok"]


def test_fallback_can_be_switched_off():
    r = solve_thermal(ring(RING_L1), fallback=False)
    lad = r.ladder
    assert not r.converged and not lad["enabled"] and not lad["used"] and lad["level"] == 0 and lad["n_attempts"] == 1


def test_all_levels_failed_is_recorded():
    r = solve_thermal(ring(RING_L1), ThermalOptions(max_outer=2))
    lad = r.ladder
    assert not r.converged and lad["used"] and lad["level"] is None and lad["n_attempts"] == 1 + len(LADDER)
    assert r.flags["outer_fallback"].startswith("all levels failed")


def test_system_result_and_summary_carry_the_record(tmp_path):
    from iescore_testkit import EXAMPLES
    from iescore.jsoncase import load_json
    from iescore.results import summary
    from iescore.sweep import fallback_columns
    from iescore.system import SolveOptions, solve_system
    case = load_json(EXAMPLES / "toy_3carrier.json")
    case.heat.fn, case.heat.tn = np.array(FN), np.array(TN)
    for k, v in RING_L1.items():
        setattr(case.heat, k, np.asarray(v, float))
    case.devices.eb, case.devices.ts, case.devices.gb = [], [], []
    for u in case.devices.cchp:
        u.heat_node = None
    res = solve_system(case, "corrected")
    fb = res.thermal_fallback["heat"]
    assert res.converged and fb["used"] and fb["level"] >= 1 and not fb["first_attempt_converged"]
    assert res.flags["thermal_fallback_used"]["heat"] == fb["level"]
    s = summary(res)
    assert s["thermal_fallback"]["heat"]["level"] == fb["level"] and s["thermal_fallback"]["cold"]["used"] is False
    col = fallback_columns(res)
    assert col["h_fallback_used"] and col["h_fallback_level"] == fb["level"] and col["c_fallback_level"] == 0
    off = solve_system(case, "corrected", SolveOptions(thermal_fallback=False))
    assert not off.converged and off.thermal_fallback["heat"]["enabled"] is False


def test_ladder_does_not_apply_to_other_solvers():
    from iescore.thermal import THERMAL_SOLVERS, DecoupledNewtonSolver, register_solver, unregister_solver

    class Other(DecoupledNewtonSolver):
        name = "test-other"

    register_solver(Other())
    try:
        r = solve_thermal(ring(RING_L1), solver="test-other")
        assert not r.converged and r.ladder["applicable"] is False and r.ladder["used"] is False
        assert r.solver == "test-other"
    finally:
        unregister_solver("test-other")
    assert "test-other" not in THERMAL_SOLVERS


def test_year_ladder_states(year_npz, raw):
    """Server-side (IESCORE_NPZ): the 2019 states that need the ladder in the legacy profile."""
    from iescore import ies134
    from iescore.system import SolveOptions, solve_system
    for ts in ("2019-03-29T00:15", "2019-03-14T08:45"):
        case = ies134.build_case(ies134.npz_inputs(raw, year_npz, ts), raw=raw)
        r = solve_system(case, "legacy")
        assert r.converged and r.thermal_fallback["heat"]["used"] and r.thermal_fallback["heat"]["level"] >= 1
        assert not solve_system(case, "legacy", SolveOptions(thermal_fallback=False)).converged


def test_several_heat_solves_aggregate_first_attempt_failures():
    """Second review: under dc_ebm_local (several heat solves per row) the first-attempt record came from the
    last solve only; now any failed requested attempt counts, and the solves with a ladder are counted."""
    from types import SimpleNamespace
    from iescore.sweep import fallback_columns, summarize
    from iescore.system import _fallback_record

    def lad(level, first_ok, outer):
        att = [{"level": 0, "converged": first_ok, "outer_iterations": outer, "message": "" if first_ok else "stalled"}]
        if not first_ok:
            att.append({"level": level, "converged": level is not None, "outer_iterations": 30, "message": ""})
        return {"applicable": True, "enabled": True, "used": not first_ok, "level": 0 if first_ok else level,
                "strategy": "requested" if first_ok else f"ladder {level}", "n_attempts": len(att),
                "outer_iterations_total": sum(a["outer_iterations"] for a in att), "attempts": att}

    rec = _fallback_record([lad(1, False, 47), lad(0, True, 12), lad(0, True, 9)])
    assert rec["used"] and rec["level"] == 1 and rec["strategy"] == "ladder 1"
    assert rec["first_attempt_converged"] is False and rec["n_first_attempt_failed"] == 1
    assert rec["first_attempt_message"] == "stalled" and rec["first_attempt_outer_iterations"] == 47 + 12 + 9
    assert rec["n_solves"] == 3 and rec["n_solves_with_ladder"] == 1 and rec["last_solve_level"] == 0
    assert rec["n_attempts"] == 4 and rec["outer_iterations_total"] == 47 + 30 + 12 + 9
    one = _fallback_record([lad(0, True, 12)])
    assert one["first_attempt_converged"] and one["level"] == 0 and not one["used"] and one["n_solves"] == 1
    failed = _fallback_record([lad(0, True, 12), lad(None, False, 50)])
    assert failed["level"] is None and failed["any_level_failed"] and failed["n_first_attempt_failed"] == 1
    col = fallback_columns(SimpleNamespace(thermal_fallback={"heat": rec, "cold": one}))
    assert col["h_fallback_used"] and col["h_fallback_level"] == 1 and col["h_first_converged"] is False
    assert col["h_n_solves"] == 3 and col["h_n_solves_with_ladder"] == 1 and col["h_n_first_failed"] == 1
    assert col["c_n_solves"] == 1 and col["c_n_solves_with_ladder"] == 0
    cen = summarize([dict(col, converged=True, row=0, ts="x")])["thermal_fallback_census"]["heat"]
    assert cen["n_first_attempt_failed"] == 1 and cen["n_solves_with_ladder_total"] == 1 and cen["n_solves_total"] == 3
