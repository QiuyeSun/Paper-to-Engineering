"""A test-only trusted pack and policy for the Zheng 2022 goldens on MATPOWER case9 (INTEG; WP8's registered pack
replaces it once the MATPOWER case24/case300 files are copied).  Never a registration: the policy is draft, its
seeds are the attack suite's test seeds, its thresholds are the design's.

    pack = make_pack()          eval/pack.TrustedPack over paperflow.repro.problems (electric_polar/1)
    pol = policy(seed_sha256)   ai4r-s9-policy/1 of the three golden schemes on case9
"""
from __future__ import annotations

import json
from pathlib import Path

PAPER = "zheng2022_thirdorder"
FX = Path(__file__).resolve().parents[1] / "fixtures" / "candidates" / PAPER
HALVING_FLOOR = 2.0 ** -10          # design (Zheng ledger): halving floor 2^-10, a declared choice


def _card() -> dict:
    return json.loads((FX / "method_card.approved.json").read_text(encoding="utf-8"))


def policy(seed_sha256: str) -> dict:
    comps = {}
    for c in _card()["components"]:
        comps[c["id"]] = {"kind": c["kind"], "role": c["role"], "rule_family": c["rule_family"],
                          "rule_params": {k: {"value": v["value"]} for k, v in c["rule_params"].items()},
                          "jacobian_kind": "exact", "cost_model": c.get("cost_model")}
    th = {"X.tight_tol": (1e-10, "1", "X"), "X.max_iter": (30, "1", "X"), "X.timeout_s": (300, "s", "X"),
          "T.electric_MVA": (1e-8, "MVA", "T"), "F.F2_rtol": (1e-9, "1", "F"), "F.F2_floor": (1e-13, "1", "F"),
          "M.M2_rel": (1e-10, "1", "M")}
    return {"schema": "ai4r-s9-policy/1", "paper_id": PAPER, "policy_version": "0.0.1", "registered_date": None,
            "status": "draft", "supersedes": None,
            "disclosure": "test-only policy of the attack suite (INTEG): the three golden schemes on MATPOWER case9",
            "pins": {}, "states": [{"id": "case9", "kind": "original", "case_ref": "case9.json"}],
            "components": comps,
            "matrix": [{"id": f"e-{c}", "state": "case9", "component": c, "start": "flat", "stop": "tight",
                        "target": "original", "binding": True, "sweep": None} for c in comps],
            "thresholds": {k: {"value": v, "unit": u, "tier": t, "informed_by_golden": False,
                               "source": "design default"} for k, (v, u, t) in th.items()},
            "claims": [{"id": "Z1", "kind": "fewer_iterations", "components": ["tocnr1"], "states": ["case9"],
                        "compare_to": "cnrm", "counting_rules": ["iterations"], "decision": {}}],
            "published": [], "sealed": {"source": "none", "sha256": None},
            "metamorphic": {"plan": [{"id": "M1", "kind": "load_scale", "params": {"delta_range": [0.01, 0.05]},
                                      "binding": True},
                                     {"id": "M2", "kind": "relabel", "params": {}, "binding": True},
                                     {"id": "M3", "kind": "start_perturbation", "params": {}, "binding": True}],
                            "seed_sha256": seed_sha256},
            "ies134": {"applicable": False, "states": [], "rules": []}, "redact": False}


def job_spec(entry, component, case_doc, pol) -> dict:
    spec = {"problem": {"family": "electric_polar/1", "options": {}}}
    if ((component or {}).get("rule_params") or {}).get("halving"):
        spec["solve_opts"] = {"choices": {"min_alpha": HALVING_FLOOR}}
    return spec


def reference(case_doc, component_id=None) -> dict:
    from paperflow.repro.problems import electric_polar as EP
    res, state = EP.reference(case_doc)
    return {"state": state, "iterations": int(res.iterations)}


def residual_rows(case_doc, state) -> dict:
    from paperflow.repro.problems import state_maps as SM
    rows = SM.trusted_rows(case_doc, state)
    return {"electric_MVA": float(rows["electric.mismatch_MVA"])}


def make_pack():
    from paperflow.repro import problems
    from paperflow.repro.eval.pack import TrustedPack
    from paperflow.repro.inputs import case as IC
    return TrustedPack(PAPER, problem=problems.build, job_spec=job_spec, reference=reference,
                       residual_rows=residual_rows, derive=IC.derive_metamorphic,
                       sources={"problem": "paperflow.repro.problems:build",
                                "derive": "paperflow.repro.inputs.case:derive_metamorphic",
                                "job_spec": __name__ + ":job_spec", "reference": __name__ + ":reference",
                                "residual_rows": __name__ + ":residual_rows"})
