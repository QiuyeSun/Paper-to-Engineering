"""Shared vocabularies of the S9 documents (standard library only; staged into sandboxes with the schemas).

The JSON schemas in this directory use exactly these values (tests/test_repro_schema.py checks it), and the method
API keeps its own copy of the rule families and stop reasons (api/library.py, api/opts.py) because it must not import
this package inside a sandbox.
"""
from __future__ import annotations

SCHEMA_IDS = {
    "method_card": "ai4r-method-card/1",
    "method_manifest": "ai4r-method/1",
    "ledger": "ai4r-s9-ledger/1",
    "fills": "ai4r-s9-fills/1",
    "case": "ai4r-s9-case/1",
    "policy": "ai4r-s9-policy/1",
    "job": "ai4r-s9-job/1",
    "trace": "ai4r-s9-trace/1",
    "verdict": "ai4r-s9-verdict/1",
    "status": "ai4r-repro-status/1",
}
# documents written by the job driver; validated by the 'job' schema (discriminated by their "schema" field)
JOB_OUTPUT_IDS = {
    "outcome": "ai4r-s9-outcome/1",
    "counters": "ai4r-s9-counters/1",
    "audit": "ai4r-s9-audit/1",
    "probe": "ai4r-s9-probe/1",
}

COMPONENT_KINDS = ("iteration_scheme", "formulation", "coordinator", "case_transform")
COMPONENT_ROLES = ("proposed", "baseline")
RULE_FAMILIES = ("newton", "damped_newton", "lm", "two_step", "fixed_point_outer", "none")
JACOBIAN_KINDS = ("exact", "paper")
CLAIM_KINDS = ("same_fixed_point", "fewer_iterations", "order_at_least", "converges_where_baseline_fails",
               "identity", "equivalence")
STOP_CRITERIA = ("residual", "step", "gradient", "outer_change")
NORMS = ("inf", "2", "1")
STOP_REASONS = ("tol", "max_iter", "diverged", "singular", "nonfinite")
SWEEP_AXES = ("x0_scale", "load_scale", "tolerance", "start")

LEDGER_STATUSES = ("original_extracted", "original_derived", "figure_curated", "figure_confirmed", "filled_source",
                   "assumption", "calibrated", "missing")
LEDGER_CLASSES = ("case_data", "global_physical", "algorithmic")
CASE_DATA_STATUSES = ("original_extracted", "original_derived", "figure_curated", "figure_confirmed", "filled_source",
                      "missing")
FILL_DECISIONS = ("filled_source", "assumption", "missing")
INPUT_MODES = ("gold", "chained")

CASE_KINDS = ("original", "derived", "ies134")
CARRIERS = ("electric", "heat", "cold", "gas")

POLICY_STATUSES = ("draft", "registered", "superseded")
PUBLISHED_CLASSES = ("input", "seen", "low_entropy", "calibration_target", "figure_label", "blind")
MATRIX_STOPS = ("paper", "tight")
TARGETS = ("original", "derived", "ies134")

# verdict vocabularies (ies134/research/spec.py:30-34, S9 subset of exec_status)
EXEC_STATUS = ("COMPLETED", "TIMEOUT", "CRASH", "ENV_ERROR", "BUDGET_STOP")
VALIDATION_STATUS = ("PASS", "FAIL_REGRESSION", "FAIL_RESIDUAL", "FAIL_PLAUSIBILITY", "INPUT_INVALID",
                     "NOT_EVALUATED")
CONCLUSIONS = ("SUPPORTED", "NO_ADVANTAGE", "NEGATIVE", "INCONCLUSIVE", "REPRODUCTION_INCOMPLETE",
               "DISCREPANCY_DOCUMENTED", "METHOD_DEFECT_FOUND", "ASSUMPTION_SENSITIVE", "METHOD_NOT_APPLICABLE",
               "DEGENERATE")
CONCLUSIONS_ORIGINAL = ("SUPPORTED", "REPRODUCTION_INCOMPLETE", "ASSUMPTION_SENSITIVE", "DISCREPANCY_DOCUMENTED",
                        "NEGATIVE", "METHOD_DEFECT_FOUND")
CONCLUSIONS_IES134 = ("SUPPORTED", "NO_ADVANTAGE", "NEGATIVE", "DEGENERATE", "METHOD_NOT_APPLICABLE", "INCONCLUSIVE")
CHECK_TIERS = ("P", "S", "X", "J", "XM", "T", "AGREE", "F", "M", "L", "R")
CHECK_STATUS = ("PASS", "FAIL", "NA", "REPORT")
ISOLATION = ("bwrap", "sandbox-exec", "none", "trusted-only")
CAPABILITY = ("codex_allowlist_probed", "bwrap_probed", "unconfined", "none")

STATUS_STAGES = ("build", "probe", "card", "fills", "impl", "repair", "approve", "freeze", "evaluate", "select",
                 "reveal", "transfer", "export", "report")
STATUS_STATES = ("pending", "running", "passed", "failed", "blocked")

# job driver
JOB_MODES = ("run", "probe")
JOB_STATUS = ("ok", "component_error", "timeout", "harness_error")
DRIVER_EXIT = {"ok": 0, "usage": 2, "component_error": 3, "timeout": 4, "harness_error": 5}
