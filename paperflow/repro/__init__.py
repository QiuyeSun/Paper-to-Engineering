"""Step 2 of the paper pipeline: reproduce a paper's contributed method and judge it with a frozen evaluator.

The in-product agent writes only the component the paper contributes (an iteration scheme on a trusted problem, a
formulation's F/J, a coordinator over trusted carrier solves, or a case transform) against the method API.  Everything
else (cases, inputs, linear algebra counting, execution, traces, evaluation, export) belongs to the harness.

    schema/    JSON schemas of every S9 document (method card, manifest, ledger, fills, case, policy, job, trace,
               verdict, status) and a standard-library validator for them
    prompts/   the frozen session prompts (card, card_repair, fills, impl, repair), pinned by prompts.sha256
    api/       the method API (Problem, Layout, Linalg, Trace, SolveOpts, Outcome, CanonicalState, protocols) and the
               trusted rule library (newton, damped_newton, lm, two_step, fixed_point_outer) used as baselines and as
               replay maps; shipped read-only into sandboxes as `ai4r_method_api`
    kit/       the trusted kit staged next to candidate code: driver.py (untrusted job runner with an import blocker,
               an audit hook and a profile tracer), blocker.py, dev_check.py, cardcheck.py, static_scan.py, rules.py

The remaining packages (problems, inputs, runner, eval, export, papers, cli) are described in the S9 design
(design_claude_2026-10-25/experiments/s9_design/s9_design_result.json, key final.final).
"""
