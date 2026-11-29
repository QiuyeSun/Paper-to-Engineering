"""S5: the formulation's unknowns and residual blocks match the approved card (from the frozen formulation's probe.json:
layout, eq_blocks, eq_refs; counts from kit/cardcheck.count_context of the original case).

    s5_problems(card_component, probe_doc, case_doc) -> [str]
    s5_check(...) -> check 'S5'  (failure: NOT_EVALUATED, CANDIDATE_INVALID)

The rules (s5_problems and the absent-carrier helpers) live in kit/cardcheck.py since S9 harden round 6 (K2 / K3): the
kit stages that file, so kit/dev_check.py shows a CARD or IMPL session the same S5 result before the final evaluation,
and cardcheck refuses a count formula that is negative on a case with the block's carrier (COUNT_NEGATIVE).  They are
re-exported here unchanged:

Rules: every card unknown block exists in the layout with exactly eval_count(count_formula) components and the
layout has no other block; every card equation maps to exactly one residual block (eq_refs[block] = equation id,
the block named by the card equation) and every residual block maps to a card equation.  On a state without one of
the card's carriers (Liu's heat-only SINCAL, electric-only IPSA), a block whose count formula names only counts of
the absent carriers is that carrier's block: it may be left out, or present with zero components, whatever its
formula gives there (S9 harden round 5, FP-3: Liu Table 1 counts such as 'n_bus - 1', all busbars but the slack,
give -1 on SINCAL); any block whose formula gives <= 0 on such a state may be left out as well.
"""
from __future__ import annotations

from typing import Mapping, Optional

from ..kit import cardcheck as CC
from ..kit.cardcheck import (CARRIER_LISTS, ELECTRIC_COUNTS, absent_count_keys, count_context_with_absent,  # noqa: F401
                             formula_names, s5_problems)
from . import rules as RU


def s5_check(card_component: Optional[Mapping], probe_doc: Optional[Mapping], case_doc: Mapping, *, entry, state,
             evidence) -> dict:
    if not card_component or probe_doc is None:
        return RU.check("S5", "S", "NA", state=state, entry=entry, label="NO_PROBE", evidence=evidence)
    probs = s5_problems(card_component, probe_doc, case_doc)
    return RU.check("S5", "S", "FAIL" if probs else "PASS", state=state, entry=entry, value=len(probs), threshold=0,
                    label="STRUCTURE" if probs else None, evidence=evidence, detail={"problems": probs[:20]})


__all__ = ["CC", "CARRIER_LISTS", "ELECTRIC_COUNTS", "absent_count_keys", "count_context_with_absent", "formula_names",
           "s5_problems", "s5_check"]
