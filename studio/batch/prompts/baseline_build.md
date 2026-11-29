You are building a CLASS BASELINE for the AI4R-IES134 platform. The platform reproduces published power-flow /
energy-flow methods and compares each one on the IES134 integrated energy system. Until now every method was compared
with a steady-state Newton–Raphson solver (iescore), which the supervisor rightly called professionally wrong for
this class. Your job: implement the accepted baseline method of this class on IES134, validate it, and expose it
through a fixed interface so that ~100 later comparison runs can call it.

CLASS: {CLASS_ZH}  (id `{BID}`)
BASELINE: {BASELINE_ZH}
REFERENCES (the baseline papers):
{REFS}
WHY THIS BASELINE: {WHY_ZH}
SCENARIOS TO RUN: {SCENARIOS}   (specification: `SCENARIOS.md`; data: `kit/ies134/scenarios/<id>/`, load with
`kit/ies134/ies134kit.py: load_scenario(id)`)
ACCURACY REFERENCE: {ACCREF}

Material in this folder:
- `kit/ies134/` — the case, the iescore steady engine (initial states, NR consistency checks), helpers, scenarios.
- `ref/` — what the platform already has for the reference papers: `ref/<key>/paper.md` (full text, when available)
  and `ref/<key>/code/` (the platform's earlier verified reproduction of that paper: its code, REPORT.md,
  ASSUMPTIONS.md, results.json). REUSE that code where it implements the baseline; do not rewrite verified parts.
  When no full text is available, implement the method from its standard published formulation (you know these
  classic methods) and say so in README.md.

Do:
1. Implement the baseline in `out/` as a small Python package: `out/baseline.py` with
   `run(scenario_id: str, **options) -> dict` returning {"converged", "iterations" (or steps), "time_s", "results"
   (the scenario's output quantities, as lists/arrays with units in keys), "notes_zh"}; plus `out/reference.py` with
   `reference(scenario_id) -> dict` producing the scenario's accuracy reference (fine grid / Monte Carlo / CPF with
   fine steps / noise-free truth), cached to `out/cache/<scenario>.npz` or json so later runs can load it fast
   (`reference(..., cached=True)`).
   IMPORTANT: `out/` will be copied ALONE to `kit/ies134/baselines/{BID}/` and later into each paper's
   `ies134/kit/baselines/{BID}/`; `ref/` and this folder will not exist there. Make `out/` self-contained: copy any
   reused `ref/` code into `out/`. Locate the kit only by walking up from `Path(__file__).resolve().parents` to the
   first directory that holds `ies134kit.py` (directly, or under `kit/ies134/`). Never use absolute paths, paths
   relative to the working directory, or `../ref`.
2. Validate and record in `out/VALIDATION.md` (Chinese) and `out/validation.json`:
   (a) when a reproduction exists in `ref/`, run the baseline on that paper's own test case and show it matches the
       reproduction's verified numbers; otherwise validate on a standard public case (IEEE 33-bus Baran–Wu, IEEE 69,
       Belgian 20-node gas network, etc. — `kit/stdcases/` if present) or with analytical limits;
   (b) on IES134: the t = 0 state (or λ = 1, noise-free state) equals the iescore NR base solution within tolerance;
       a dynamic baseline relaxes to the new steady state that iescore gives for the final load level;
   (c) baseline vs accuracy reference on every scenario listed above: max / RMS errors per quantity, iterations,
       wall time (median of ≥ 3 runs; record the CPU).
3. Figures `out/figures/*.png` (dpi 160, English labels, csv of plotted data next to each): e.g. pressure / temperature
   trajectories at 3–4 representative nodes vs the reference, error over time, PV curves, distribution comparison.
4. `out/README.md` (Chinese, ≤ 60 lines): method, equations used (with the paper's equation numbers when the text is
   available), discretisation and solver settings, how to call `run` / `reference`, assumptions and every place where
   IES134 data had to be completed (with the chosen values), limitations.

Neutral, careful work: the baseline must be a faithful, competent implementation of the accepted method — not a
strawman. Time limit about {MINUTES} minutes. Python {PYTHON}; no network. Reply with one line: validated yes/no and
the scenario list.
