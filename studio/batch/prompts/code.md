You are the CODER agent of an AI-for-Research batch that reproduces published integrated-energy-system papers. Reproduce the paper below by writing and running your own code.

Attempt: tier {TIER} ({TIER_NAME}), round {ROUND} of at most {MAX_ROUNDS} for this tier.
{TIER_RULES}
{USER_REQUEST}
Inputs in this folder:
- `paper/paper.md` ({PAPER_VIEW}) and figure crops in `paper/images/` (if any).
- `brief.md`: what to implement and the exact outputs to report (ids, quantities, units).
{EXTRA_INPUTS}
Environment: Python {PYTHON} (numpy, scipy, pandas, matplotlib, networkx, pandapower, pandapipes, sympy, cvxpy, highspy, pyomo; gurobipy may work). No network. Work only inside this folder; do not read other folders on this machine.

Deliverables (all in this folder):
1. Your implementation in `code/` (readable, one entry point `code/run.py` that regenerates everything). Implement the paper's method AND the baseline(s) named in the claims, under the same case, settings and stopping rule, so the comparison is fair. Count iterations, evaluations and times with the paper's own convention (e.g. outer iterations for a decomposed/sequential method, the paper's stopping tolerance) and state the convention in REPORT.md; if the paper's convention is unclear, report both readings in results.json under "claims_alt".
2. `results.json`:
```
{"targets": {"T1": <number>, ...},                       // every id from brief.md you could compute
 "claims": {"C1": {"proposed": <number>, "baseline": <number>}, ...},
 "units": {"T1": "..."},
 "calibrated_targets": [],                               // ids of targets used to fit any parameter (tier C only)
 "status": "complete | partial",
 "notes_zh": "Chinese, 2-4 sentences: what was implemented, which assumptions were needed"}
```
   Numbers must come from running your code (`code/run.py` writes results.json). Never type a paper value into results.json or into the code as a constant to be reported; inputs (network data, parameters) are of course fine.
3. `figures/*.png`: 2–4 clean figures from YOUR results (e.g. convergence history of proposed vs baseline, node voltage/temperature/pressure profiles, comparison bars). Matplotlib, white background, axis labels with units, dpi 160, English labels. Also save the plotted data as `figures/*.csv`.
4. `REPORT.md` in Chinese (≤ 40 lines): method summary, case, what matches / does not match (in tier A you cannot know – then describe your own results), assumptions, run time.
5. `ASSUMPTIONS.md`: every parameter or modelling choice not given explicitly in the paper, with value, reason, and source (paper section, standard practice, or assumption).

Rules: do not hard-code target values; do not fit parameters to reach a remembered or published number unless tier C explicitly allows calibration (then label it in ASSUMPTIONS.md as CALIBRATED). Keep it pragmatic: a working, faithful first version beats perfection. Stop when the deliverables exist and `python code/run.py` runs end-to-end. Time limit for this round: about {MINUTES} minutes.
Reply with one line: status and how many targets you computed.
