"""WP4 runner: the agent side of S9 (R1 build, R2 probe, R3-R5 sessions, R6 freeze) and the Linux qualification.

    task.py           build_run (sandbox outside the repository, pristine copies, leak / sealed-token / solved gates),
                      per-stage staging (approved card, ledger A0, fills inputs, jobs, feedback, task texts); every
                      staging step first restores work/'s staged parts from pristine/ and writes new files only (no
                      link is ever followed or mirrored)
    run.py            probe and run_session through providers.adapters.get_backend with capability records
                      (codex_allowlist_probed | bwrap_probed | unconfined), network False, web search and image
                      generation off, rollout audit (paperflow.read.audit.audit_rollout), one bounded relaunch
    card_review.py    the reviewer's card rejection (contract/card_review_r<k>.json) and the scrubbed feedback of card
                      repair round k (work/feedback/card_r<k>.json); the gate of `session --stage card --round k`
    reaudit.py        `reaudit`: the recorded Codex sessions audited again from their rollouts with the current audit
                      code before freeze (audit_original kept, reaudit record, ok recomputed by run.session_ok; a
                      flagged outside path is cleared only when the operator names it, --clear-outside)
    freeze.py         frozen/r<k>/ with SHA256SUMS under the tree rules; candidate_digest
    confine.py        bwrap wall for non-Codex backends on Linux (and the outer wall for Codex on Linux, with a
                      harness-only $AI4R_S9_CODEX_HOME); an allow-list environment inside the wall
    redact.py         redaction of reported-result anchors, switched by policy.redact
    qualify_linux.py  PASS or BLOCKED (with reasons) for Codex sessions under a bwrap wall on a Linux host
    fills_check.py    schema-level fills validator staged as work/tools/validate_fills.py until WP3's is present
    interp.py         one interpreter per host (D1): pinned() = $AI4R_REPRO_PYTHON or this interpreter, describe(),
                      the build comparison of the CLI; the agent gets it as python / python3 (work/tools/bin shims)
    trusted_kit.py    the evaluator's trusted root staged into the work kit for dev_check (D2): paperflow/repro/
                      {api,problems} and only the iescore modules in the import closure of problems.carriers, with
                      iescore.system as a data-class stub (no coupled solver)

Nothing here imports candidate code or evaluates it (that is paperflow.repro.eval).
"""
