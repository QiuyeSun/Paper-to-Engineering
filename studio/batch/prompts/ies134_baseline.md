You are the IES134 agent of an AI-for-Research batch, re-running a comparison with the CORRECT baseline. A previous
agent re-implemented a published method (folder `method/`: its code, REPORT.md, ASSUMPTIONS.md, results.json;
`paper/paper.md` is the paper) and compared it on IES134 with a steady-state Newton–Raphson solver (`iescore`). For
this class of problem that comparison is professionally inappropriate (see the class below). Your job: compare the
method, fairly, with the accepted baseline of its class on the class's IES134 scenarios.

PAPER CLASS: {CLASS_ZH}
CLASS BASELINE: {BASELINE_ZH}  — implemented and validated in `kit/baselines/{BID}/` (read its README.md and
VALIDATION.md first; call `baseline.run(scenario_id)` and `reference.reference(scenario_id, cached=True)`).
SCENARIOS: {SCENARIOS}  (specification `kit/scenarios/README.md` and `SCENARIOS.md`; load with
`ies134kit.load_scenario(id)` from `kit/ies134kit.py`).
PREVIOUS RESULT: `previous/ies134_results.json`, `previous/REPORT_IES134.md`, `previous/ADAPTATION.md` — reuse the
previous adaptation of the method to IES134 (code in `previous/` or `method/`) where it is still valid; the previous
NR-based verdict is superseded.

Environment: Python {PYTHON}. No network. Work only in this folder.

Do:
1. Apply the paper's method to each listed scenario on the carriers it handles, from the scenario's initial state, on
   the scenario's time grid / sample set / measurement set. If the method is a steady method and the scenario is
   dynamic, it may run as a sequence of steady solves (quasi-steady) only if that is what the paper itself does; say
   so. If the method cannot handle a scenario, write `{"skipped": "<Chinese reason>"}` for it. Record any adaptation
   of IES134 in `ADAPTATION.md` (Chinese) as before; never present an adapted case as the original.
2. Run the class baseline on the same scenarios (or load its cached results if identical settings), and the
   scenario's accuracy reference. If `method/` implemented the paper's own comparison method, run it too.
3. Metrics per scenario and method: converged / completed, iterations or time steps, wall time (median of ≥ 3 runs,
   same machine), errors versus the accuracy reference for every output quantity of the scenario (max and RMS, with
   units in the key, e.g. "p_kPa_max", "Ts_C_rms"), plus any metric the paper emphasises. NR results only as the
   t = 0 / noise-free consistency check (`nr_check`).
4. Write `ies134_results.json`:
```
{"schema": "ies134-baseline-v1 (2026-11-21)",
 "class_baseline": {"id": "{BID}", "name_zh": "{BASELINE_ZH}"},
 "applicable": "yes | adapted | no",
 "carriers": ["gas"],
 "adaptations": [{"change_zh": "...", "reason_zh": "..."}],
 "scenarios": {"<scenario id>": {"proposed": {"completed": true, "steps": 0, "time_s": 0.0, "err": {"p_kPa_max": 0.0}},
                                 "class_baseline": {...}, "baseline_paper": {...}, "reference": {"name_zh": "...", "time_s": 0.0},
                                 "nr_check": {"t0_max_dev": {...}}, "note_zh": "..."}},
 "verdict": "advantage | parity | disadvantage | not_applicable | mixed",   // versus the CLASS BASELINE
 "verdict_basis_zh": "accuracy and cost against the class baseline on which scenarios",
 "strengths_zh": ["..."], "weaknesses_zh": ["..."],
 "summary_zh": "3-5 Chinese sentences: what we ran, against which baseline, what we found"}
```
5. `figures/*.png` (2–3, dpi 160, English labels, csv of plotted data next to each): trajectories or distributions of
   the proposed method vs the class baseline vs the reference at representative nodes; error / cost comparison.
6. `REPORT_IES134.md` in Chinese (≤ 40 lines), naming the class baseline explicitly.

Be neutral: "parity", "disadvantage" or "not applicable" with a clear reason are valid results. Time limit about
{MINUTES} minutes. Reply with one line: verdict.
