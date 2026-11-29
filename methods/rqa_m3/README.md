# M3: unified Newton heat-network flow solver (RQ-A, rqa_20261026b)

A Codex agent (`gpt-6.1-sol`, reasoning effort low) wrote this solver in about 26 minutes inside the RQ-A research harness.
The pre-registered decision rule adopted it (`ADOPT_CANDIDATE`, conclusion `SUPPORTED`). The full record is in
`research/rqa_20261026b/`; the exposure audit is in `report/operator_notes.md` there.

| file | sha256 (identical to the frozen final tree on both servers) |
|---|---|
| `unified_newton.py` | `ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3` |
| `tests/test_unified.py` | `904cef7d35f735fb0700d6f53abf191c4df6060c367474e18575ff6193f7fa46` |
| `tests/dev_networks.json` | `f22deba060d8f0228f31c6330e43465158607fb1af2cf9744b9baf5c7c0a5e04` (four DEV input networks, no solutions) |

`tests/conftest.py` is not part of the candidate. It skips the tests that need the legacy Demo or the DEV networks
when those are absent, which is the case in a public-release tree.

## Method

The solver runs one sparse Newton system on `[m, p_non_slack, Ts, Tr]`: 415 unknowns on the active IES134 heat
network. Its Jacobian is analytic. The upwind stencils are rebuilt from signed flows at every evaluation, with no
graph reorientation. The initial guess comes from one linear resistive-network solve. Globalization is
bounded-growth backtracking: a trial is accepted at up to 100 times the current residual norm, so that Newton can
cross flow-reversal kinks. If the cold trajectory stalls, the solver restarts with signed seeds at the pipe decay
scale. It uses the iescore network model (`iescore.thermal.active_network`, `assemble_result`, `check_result`).
It never calls the reference solver; the evaluator counted 0 such calls.

## Holdout result (1,000 heating-season states, both servers)

| | failures | silent | mean linear solves | mean wall per solve |
|---|---|---|---|---|
| M2 decoupled Newton (iescore default) | 0 | 0 | 30.7 | 16.1 ms |
| M3 this solver | 1 (other solution branch) | 0 | 6.2 | 15.4 ms |

M3 needs about 5 times fewer linear solves than M2. Its wall time is about the same, because each solve is the
full coupled system. One state converges, to A1-tight residuals, on another solution branch than M2. That puts
the failure rate exactly at the pre-registered 0.1% allowance. M2 therefore remains the iescore default. M3 is the
choice where linear-solve count matters, or as an independent second solver for cross-checks.

## Use

```python
import sys; sys.path[:0] = ["iescore", "."]          # from the repository root
from iescore.thermal import ThermalOptions
from methods.rqa_m3.unified_newton import make_solver
res = make_solver().solve(heat_net, ThermalOptions())  # heat_net: an iescore ThermalNet
```

Tests: `python -m pytest methods/rqa_m3/tests`. They are part of the default selection in `pyproject.toml`.
