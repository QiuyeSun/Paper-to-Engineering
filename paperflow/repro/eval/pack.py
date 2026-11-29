"""The trusted side the evaluator calls: problems (WP2), cases and derivations (WP3), paper packs (WP7, WP8, WP12).

The evaluator never imports candidate code; everything it recomputes goes through one TrustedPack.  INTEG wires the
real one from paperflow.repro.problems, paperflow.repro.inputs.case and paperflow.repro.papers.<id>.trusted
(load_pack); tests use the toy pack in tests/fixtures/eval/toy_pack.py.  A hook that is None makes the leaves that
need it NA (with label PACK_HOOK_MISSING), never PASS.

Hooks (all parent-side, deterministic):
  problem(family, case_doc, options) -> api.Problem              trusted problem of an iteration-scheme entry
  job_spec(entry, component, case_doc, policy) -> dict           job fields the policy cannot express: problem
                                                                 {family, options}, solve_with, carriers, coupling
                                                                 {layout, x0, params}, solve_opts overrides
  reference(case_doc, component_id) -> {"state": CanonicalState, ...}    trusted tight reference of a state
  residual_rows(case_doc, state) -> {row: value}                 trusted physics rows (T): electric_MVA,
                                                                 heat_continuity_kg_s, heat_loop_rel,
                                                                 heat_temperature_K, coupling_MW, check_result_ok,
                                                                 and, for paper-stop runs, rows named in policy
                                                                 thresholds 'T.paper.<row>'
  derived(case_doc, state) -> {s6 quantity: value}               derived quantities for AGREE (el_slack_P_MW, ...)
  complete_state(case_doc, state) -> CanonicalState              fill a partial state (PV Vm, slack Va, ...)
  state_of(component_id, case_doc, layout, x, *, cand_state=None, cand_x=None) -> CanonicalState
                                                                 state of a non-canonical candidate layout (the
                                                                 candidate's own pair (cand_x, cand_state) may fix
                                                                 its temperature basis)
  layout_vector(component_id, layout, state, *, case_doc=None, cand_state=None, x=None) -> x
                                                                 a trusted state in the candidate's layout (XM)
  formulation_start(component_id, layout, case_doc, rule, *, cand_state=None, x=None) -> x
                                                                 the registered start of a formulation in the
                                                                 candidate's layout (F1 pins X[0] to it; without
                                                                 the hook the start is self-reported and claims that
                                                                 count iterations or starts are INCONCLUSIVE); x0=
                                                                 the candidate's own flat start (a sweep start
                                                                 built before the run, job x0_vector)
  canonical_offset(component_id, layout, case_doc, *, cand_state=None, x=None) -> offset
                                                                 per-unknown additive offset to the canonical basis
                                                                 (degC temperatures): M3 and XM.path move unknowns
                                                                 there (S9 harden round 3, MATH-4)
  formulation_rows(component_id, case_doc, state) -> {name: array}
                                                                 trusted per-element residual forms of a state; every
                                                                 row of a formulation's F off the root must be a
                                                                 constant multiple of one element ('span:' arrays: a
                                                                 combination) (XM.path, round 3, SEC-1; without the
                                                                 hook XM.path is NA and iteration claims INCONCLUSIVE)
  coordinator_map(case_doc, job) -> api.FixedPointProblem        G from trusted carrier solves + coupling rows
  coordinator_state(case_doc, job, x) -> CanonicalState          full state at an outer iterate
  derive(case_doc, item, draw) -> (case_doc, info)               metamorphic case (M1..M4) from the plan item
                                                                 and seeded draws; info: {id_map, x0_rule,
                                                                 coupling_x0, scale}
  corner(case_doc, ledger_entry, value) -> case_doc              assumption corner (L3)
  published_value(entry, ctx) -> float | None                    'ours' of a published entry (R)
  ies134_rule(rule, ctx) -> bool | None                          extra mechanical IES134 predicates
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Callable, Optional

HOOKS = ("problem", "job_spec", "reference", "residual_rows", "derived", "complete_state", "state_of",
         "layout_vector", "formulation_start", "canonical_offset", "formulation_rows", "coordinator_map",
         "coordinator_state", "derive", "corner", "published_value", "ies134_rule")


# ies134_ledger(case_docs) -> {entries}: the transfer ledger the IES134 target's L1 checks the IES134 case parameters
# and the jobs' reads against (S9 harden round 3, MATH-3)
EXTRAS = ("original_case", "ies134_cases", "coupling_powers", "eh_degeneracy", "policy", "ledger", "sealed_values",
          "ies134_ledger")


class PackHookMissing(LookupError):
    def __init__(self, hook: str):
        super().__init__(f"the trusted pack has no {hook!r} hook")
        self.hook = hook


@dataclass
class TrustedPack:
    paper_id: str
    problem: Optional[Callable] = None
    job_spec: Optional[Callable] = None
    reference: Optional[Callable] = None
    residual_rows: Optional[Callable] = None
    derived: Optional[Callable] = None
    complete_state: Optional[Callable] = None
    state_of: Optional[Callable] = None
    layout_vector: Optional[Callable] = None
    formulation_start: Optional[Callable] = None
    canonical_offset: Optional[Callable] = None
    formulation_rows: Optional[Callable] = None
    coordinator_map: Optional[Callable] = None
    coordinator_state: Optional[Callable] = None
    derive: Optional[Callable] = None
    corner: Optional[Callable] = None
    published_value: Optional[Callable] = None
    ies134_rule: Optional[Callable] = None
    sources: dict = field(default_factory=dict)        # {hook: 'module:function'} for the record
    extras: dict = field(default_factory=dict)         # INTEG: other trusted helpers of the paper pack used by the
    #                                                    orchestrator and export (original_case, ies134_cases,
    #                                                    coupling_powers, eh_degeneracy), never by the leaves

    def extra(self, name: str):
        return self.extras.get(name)

    def has(self, hook: str) -> bool:
        return getattr(self, hook, None) is not None

    def need(self, hook: str) -> Callable:
        fn = getattr(self, hook, None)
        if fn is None:
            raise PackHookMissing(hook)
        return fn


def _try(modname: str):
    try:
        return importlib.import_module(modname)
    except ImportError:
        return None


def load_pack(paper_id: str) -> TrustedPack:
    """The repository pack of a paper: paperflow.repro.problems (problem = build), paperflow.repro.inputs.case
    (derive, corner) and paperflow.repro.papers.<paper_id>.trusted (everything else).  Missing modules leave
    their hooks None (INTEG: the problems, inputs and papers packages are written by WP2, WP3, WP7/WP8)."""
    pack = TrustedPack(paper_id)
    problems = _try("paperflow.repro.problems")
    if problems is not None and hasattr(problems, "build"):
        pack.problem = problems.build
        pack.sources["problem"] = "paperflow.repro.problems:build"
    inputs_case = _try("paperflow.repro.inputs.case")
    for hook, name in (("derive", "derive_metamorphic"), ("corner", "assumption_corner")):
        fn = getattr(inputs_case, name, None) if inputs_case is not None else None
        if fn is not None:
            setattr(pack, hook, fn)
            pack.sources[hook] = f"paperflow.repro.inputs.case:{name}"
    trusted = _try(f"paperflow.repro.papers.{paper_id}.trusted")
    if trusted is not None:
        for hook in HOOKS:
            fn = getattr(trusted, hook, None)
            if callable(fn):
                setattr(pack, hook, fn)
                pack.sources[hook] = f"paperflow.repro.papers.{paper_id}.trusted:{hook}"
        for name in EXTRAS:
            fn = getattr(trusted, name, None)
            if callable(fn):
                pack.extras[name] = fn
    return pack
