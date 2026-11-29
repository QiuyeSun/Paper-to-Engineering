"""WP5: the frozen two-phase evaluator of S9 (s9_design final.evaluator).

Candidate code runs only in untrusted children (kit/driver.py under bwrap on Linux, sandbox-exec on macOS recorded
as dev-grade; Windows re-judges stored outputs only).  This trusted side never imports candidate code and never
calls a model (no providers import anywhere in eval/: tests/test_repro_eval_rules.py greps it): every binding leaf
is recomputed from the children's iterates, states and probe answers with trusted problems and paper packs.

    isolate      detect / wrap / run: the untrusted job runner (bwrap, sandbox-exec, none; Windows refused)
    execute      ChildExecutor (fresh confined child per job), StoredExecutor (--trusted-only), X1, X2
    jobs         ai4r-s9-job/1 documents of the registered matrix; candidate digest
    pack         TrustedPack: the hooks into problems/ (WP2), inputs/ (WP3), papers/<id>/trusted.py (WP7, WP8)
    protocol     P1-P5          static  S1-S4          structure  S5          similarity  S6 (report-only)
    xmodel       J, XM          physics T, SILENT      agree      AGREE (S6 Tier A via cases/s6/s6_policy.py)
    trace        F1, F3, F4     replay  F2 (+ halving / LM predicates)   claims  F5
    metamorphic  M1-M4          ledgercheck  L1-L3     published  R tier, reveal-once
    verdict      decision table into exec_status / validation_status / conclusion, deterministic bytes
    feedback     feedback.json between repair rounds (no sealed bytes, roots or seeds)
    evaluate     evaluate_round / rejudge / Reveal: the orchestration of one round
    rules        leaf catalogue, check records, thresholds, the registered replay rule
    compare      A7 cross-host consistency of two verdicts (decision D4: identical statuses, T1-NUM numbers)

Tolerances of AGREE and R go through cases/s6/s6_policy.py (bound, within, gate_passes, tier_c_rule).
"""
from __future__ import annotations

EVALUATOR_VERSION = "ai4r-s9-eval/1"

__all__ = ["EVALUATOR_VERSION"]
