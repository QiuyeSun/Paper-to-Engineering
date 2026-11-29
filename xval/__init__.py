"""xval: the S6 cross-validation harness (policy cases/s6/policy_v<N>.yaml; reference checker cases/s6/s6_policy.py).

A registered S6 gate is executed only through this harness, which judges it with the registered tolerances
(s6_policy.gate_passes) and logs every execution (rules R5, R13; signoff item SO-7). Standard library + numpy +
PyYAML only. Run from the repository root (or a server snapshot's root, with its stamp; see xval/transfer.py).

    import numpy as np
    import xval

    def compute():
        ...                                   # run the engine and the other side at the registered settings
        return xval.Result(
            engine={"heat_m_kg_s": m_eng, "heat_Ts_K": ts_eng, "heat_Tr_K": tr_eng, "heat_slack_nodal_MW": [p_eng]},
            reference={"heat_m_kg_s": m_ref, "heat_Ts_K": ts_ref, "heat_Tr_K": tr_ref, "heat_slack_nodal_MW": [p_ref]},
            states=["base"],                                       # python -m xval describe GATE lists them
            settings={"tespy": {"min_iter": 12, "scaled_residual": 3e-15},
                      "external_tight": {"achieved_residual": 4e-13}},
            codes={"tespy": "0.11.3"}, elements={"heat_m_kg_s": pipe_labels})
        # or: raise xval.Blocked("pandapipes cannot express constant lambda")

    rec = xval.run_gate("SYN-A-TESPY", compute, area="heat_tespy",
                        settings={"iescore_M2_tight": {"tol_hyd_mass": 1e-15, "tol_q": 1e-14, "tol_T": 1e-13,
                                                       "max_outer": 2000, "stall_outer": 400}})
    rec["outcome"], rec["flags"], rec["record_path"]

Module-level functions use the default harness (the repository's xval/results/s6, cases/s6, real provenance).
CLI: python -m xval {describe,manifest,status,verify,import-disclosed,import-evidence,stamp,push,fetch,merge,blocked,
record-fix,run-check,run-pytest,selftest}.

S6a-2c (xval 1.2.0): an engine run setting that reports converged False makes an execution partial (decision D2); the
round-off floors iescore_electric_tight_floor / external_tight_floor are checked when the policy in force registers
them (D3, xval.floor, xval.registered); executions imported from evidence are logged with Harness.log_imported
(D5, xval.imported); the private case's records live in xval/results/s6/private/ and the public manifest is redacted
(D6); every external interpreter's env identity and the work logs of a run are kept in its record (D7).
S6a-2c review fixes (xval 1.3.0): S_el is built by xval.floor's own numpy makeYbus (no engine code) and recomputed by
the harness from the shared case arrays, with the registered Barry value checked; an S_h entry carries its per-row
table; pandapower's floor is tolerance_mva = tol_eff (its per-unit mismatch); work logs are kept on the error, not_run
and invalid paths (attach_logs) and hashed only for a case that is not public outside the private tree; the season
gates read the sample of the policy in force (xval.gates.leg) and hand over the legacy runs' logs.
S6a-2c hardening (xval 1.3.1): a record is a file named <execution id>.json (xval.store.is_record_name; a side file
never ends in '.json', and a file under records/ that is neither is an integrity problem); per-state entries of a run
setting (external_tight_floor entries <code>@<state>, an engine setting's per-state converged flags) must cover every
state of the gate; a sign-off check counts only when it ran under the policy in force at a commit that descends from
that policy's registration commit on a tree with no uncommitted change outside the results tree (fresh_dirty and,
without git, unchecked: not counted), and check and fix records are held to rule R11 as execution records are;
pandapower's reported generator powers must be those of its own internal solution within an absolute bound far below
the gates' tolerances, a PV generator's P its set point (xval.gates.elec.pandapower_power_check); a legacy season time
converges only when its heat and cold loops broke before the cap that the sample's registered 'converged' text states
and the MAIN.m that ran has (xval.gates.leg).
"""
from __future__ import annotations

from .harness import GATE_ENV, OUTCOMES, XVAL_VERSION, Blocked, Harness, Result, attach_logs
from .policy import PolicyError

__all__ = ["Blocked", "Result", "Harness", "PolicyError", "attach_logs", "run_gate", "log_partial", "log_imported", "log_blocked",
           "run_pytest",
           "record_fix", "log_check", "import_disclosed", "write_manifest", "build_manifest", "gate_entries",
           "describe", "default", "GATE_ENV", "OUTCOMES", "XVAL_VERSION"]

_DEFAULT = None


def default() -> Harness:
    """The default harness (created on first use)."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Harness()
    return _DEFAULT


def run_gate(gate_id, compute_fn, *, area, **kw) -> dict:
    """Harness.run_gate on the default harness: execute one registered gate and log it (see its docstring).
    Keywords: settings, codes, exploratory, partial, gate_env, command, notes, inputs, run_label."""
    return default().run_gate(gate_id, compute_fn, area=area, **kw)


def log_partial(gate_id, *, area, outcome, quantities, reason, **kw) -> dict:
    """Harness.log_partial: log a disclosed partial execution (never a complete run)."""
    return default().log_partial(gate_id, area=area, outcome=outcome, quantities=quantities, reason=reason, **kw)


def log_imported(gate_id, *, area, outcome, quantities, policy, execution_id, import_kind, caveat, source, **kw) -> dict:
    """Harness.log_imported: log an execution imported from evidence (decision D5; not an execution by xval)."""
    return default().log_imported(gate_id, area=area, outcome=outcome, quantities=quantities, policy=policy,
                                  execution_id=execution_id, import_kind=import_kind, caveat=caveat, source=source, **kw)


def log_blocked(gate_id, *, area, reason, **kw) -> dict:
    """Harness.log_blocked: log a gate that cannot be run as registered (not_run with the reason)."""
    return default().log_blocked(gate_id, area=area, reason=reason, **kw)


def run_pytest(gates, pytest_args, *, area, reason, **kw) -> list:
    """Harness.run_pytest: run repository tests that compute gates with AI4R_S6_GATE_RUN=1, one record per gate."""
    return default().run_pytest(gates, pytest_args, area=area, reason=reason, **kw)


def record_fix(gate_ids, *, commit, reason) -> dict:
    return default().record_fix(gate_ids, commit=commit, reason=reason)


def log_check(item, check, *, command, returncode, output=b"", started_utc=None) -> dict:
    return default().log_check(item, check, command=command, returncode=returncode, output=output,
                               started_utc=started_utc)


def gate_entries(gate_id) -> dict:
    """{entry: registered tolerance} a complete run of the gate returns (tolerance map + named extra entries)."""
    return default().gate_entries(gate_id)


def describe(gate_id) -> dict:
    """What a complete run of the gate needs: entries, registered states, run settings and checked values."""
    from .cli import describe as _d
    return _d(default(), gate_id)


def import_disclosed() -> list:
    from .disclosed import import_disclosed as _imp
    return _imp(default())


def write_manifest() -> dict:
    """Build and write xval/results/s6/manifest.json (SO-7); returns the manifest."""
    from . import manifest as _m
    return _m.write(default())[1]


def build_manifest() -> dict:
    """The manifest as a dict, not written."""
    from . import manifest as _m
    return _m.build(default())
