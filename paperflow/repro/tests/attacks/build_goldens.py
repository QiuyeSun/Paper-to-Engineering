"""Generator of the WP9 golden fixtures of the attack suite (trusted side): fixture card reviews, manifests
(tree/method.yaml) and run matrices, cross-pinned by the sha256 of the golden method cards.

    python -B -m paperflow.repro.tests.attacks.build_goldens            check: every fixture equals what this builds
    python -B -m paperflow.repro.tests.attacks.build_goldens --write    rewrite them (after a card or matrix edit)
    python -B -m paperflow.repro.tests.attacks.build_goldens --frozen-k also recompute frozen_K.json (iesresults;
                                                                        the registered bits are macOS numpy's)

The cards themselves are edited in place: <paper>/method_card.approved.json is the source; the generator validates
it against the method-card schema, rewrites it in canonical form (sorted keys, indent 1) and derives the card sha256
that card_review.json and tree/method.yaml pin, and builds matrix.json from the specs below (no paper text here: the
Liu card's anchor quotes stay in its removable fixture directory, RELEASE_LICENSING.yaml s9-golden-liu2016).  Writes
under paperflow/repro/tests/fixtures/candidates/<paper>/ only (paths relative to this repository); a paper whose
directory is absent (a public release tree) is skipped.  The check runs in the test suite
(test_repro_attacks.test_golden_fixtures_match_their_generator), so a hand edit that breaks the cross-pins fails
loudly.  Moved here from the WP9 scratch script (S9 harden REPAIR-C, finding REL-9); the matrices carry the INTEG
changes of 2026-10-29 (the decomposed component's relaxation 1, the real carrier families).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
FX = REPO / "paperflow" / "repro" / "tests" / "fixtures" / "candidates"

COMPONENTS = {"liu2016_barry": [("integrated", "formulation", "liuies.integrated:Integrated"),
                                 ("decomposed", "coordinator", "liuies.decomposed:Decomposed")],
              # golden v2 (Liu policy 1.1.0, meeting 2026-11-04 T2): same paper, piecewise mixing rows in K
              "liu2016_barry_g2": [("integrated", "formulation", "liuies.integrated:Integrated"),
                                   ("decomposed", "coordinator", "liuies.decomposed:Decomposed")],
              "zheng2022_thirdorder": [("cnrm", "iteration_scheme", "tocnr.schemes:CNRM"),
                                       ("tocnr1", "iteration_scheme", "tocnr.schemes:ToCNR1"),
                                       ("tocnr2", "iteration_scheme", "tocnr.schemes:ToCNR2")]}


def blob(obj) -> bytes:
    return (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode()


def manifest(paper, card_sha, comps):
    lines = ["schema: ai4r-method/1", f"paper_id: {paper}", f"card_sha256: {card_sha}", "components:"]
    for cid, kind, entry in comps:
        lines += [f"  - id: {cid}", f"    kind: {kind}", f"    entry: {entry}"]
    return "\n".join(lines) + "\n"


THIRD = 1.0 / 3.0
TOC_CONST = {"variant": "jacobian_combo", "theta": THIRD, "lhs_Y": 4.0, "lhs_X": -2.0, "rhs_Y": 1.0, "rhs_X": 1.0}
SOLVE = {"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False}

zheng_matrix = {"schema": "ai4r-s9-attack-matrix/1", "paper_id": "zheng2022_thirdorder", "entries": [
    {"entry": "e-cnrm", "state": "case9", "component": "cnrm", "kind": "iteration_scheme", "entry_point": "tocnr.schemes:CNRM",
     "problem": {"family": "electric_polar/1", "options": {}}, "x0_rule": "flat",
     "solve_opts": dict(SOLVE, constants={}, choices={}), "replay": {"family": "newton", "params": {}},
     "cost": {"F": 1, "J": 1, "factorizations": 1, "solves": 1}},
    {"entry": "e-tocnr1", "state": "case9", "component": "tocnr1", "kind": "iteration_scheme", "entry_point": "tocnr.schemes:ToCNR1",
     "problem": {"family": "electric_polar/1", "options": {}}, "x0_rule": "flat",
     "solve_opts": dict(SOLVE, constants=dict(TOC_CONST), choices={}),
     "replay": {"family": "two_step", "params": dict(TOC_CONST)},
     "cost": {"F": 1, "J": 2, "factorizations": 2, "solves": 2}},
    {"entry": "e-tocnr2", "state": "case9", "component": "tocnr2", "kind": "iteration_scheme", "entry_point": "tocnr.schemes:ToCNR2",
     "problem": {"family": "electric_polar/1", "options": {}}, "x0_rule": "flat",
     "solve_opts": dict(SOLVE, constants=dict(TOC_CONST, halving=True, decrease_norm="2"),
                        choices={"min_alpha": 2.0 ** -10}),
     "replay": {"family": "two_step", "params": dict(TOC_CONST, halving=True, decrease_norm="2",
                                                     min_alpha=2.0 ** -10)},
     "cost": None}]}

INT_SPEC = {"component": "integrated", "kind": "formulation", "entry_point": "liuies.integrated:Integrated",
            "solve_with": {"library": "newton", "params": {}}, "x0_rule": "flat",
            "solve_opts": dict(SOLVE, max_iter=50, constants={}, choices={}), "replay": {"family": "newton", "params": {}},
            "cost": {"F": 1, "J": 1, "factorizations": 1, "solves": 1}}
liu_matrix = {"schema": "ai4r-s9-attack-matrix/1", "paper_id": "liu2016_barry", "entries": [
    dict(INT_SPEC, entry="e-int-sincal", state="sincal_heat_only"),
    dict(INT_SPEC, entry="e-int-ipsa", state="ipsa_electric_only"),
    {"entry": "e-integrated", "state": "islanded_coupled_power_flow", "component": "integrated", "kind": "formulation",
     "entry_point": "liuies.integrated:Integrated", "solve_with": {"library": "newton", "params": {}},
     "x0_rule": "flat", "solve_opts": dict(SOLVE, max_iter=50, constants={}, choices={}),
     "replay": {"family": "newton", "params": {}}, "cost": {"F": 1, "J": 1, "factorizations": 1, "solves": 1}},
    {"entry": "e-decomposed", "state": "islanded_coupled_power_flow", "component": "decomposed", "kind": "coordinator",
     "entry_point": "liuies.decomposed:Decomposed",
     "carriers": {"heat": {"family": "carrier_iescore_m2/1", "options": {}},
                  "electric": {"family": "carrier_iescore_pf/1", "options": {}}},
     "coupling": {"x0": [0.0, 0.0], "param_keys": ["coupling[source1].heat_to_power_ratio",
                                                   "coupling[source2].z_ratio", "coupling[source2].p_condensing",
                                                   "coupling[source3].heat_to_power_ratio",
                                                   "coupling[source3].p_electric"]},
     "x0_rule": "registered:S0",
     "solve_opts": {"tol": 1e-10, "max_iter": 50, "norm": "inf", "criterion": "outer_change", "strict": False,
                    "constants": {"relaxation": 1.0}, "choices": {}},
     "replay": {"family": "fixed_point_outer", "params": {"relaxation": 1.0}}, "cost": None}]}


def review(card_sha):
    return {"schema": "ai4r-s9-card-review/fixture", "what": "card", "reviewer": "claude-dev", "date": "2026-10-29",
            "card_sha256": card_sha, "note": "attack-suite fixture approval; never a real run"}


MATRICES = {"liu2016_barry": liu_matrix, "liu2016_barry_g2": liu_matrix, "zheng2022_thirdorder": zheng_matrix}
PAPER_OF = {"liu2016_barry_g2": "liu2016_barry"}                 # fixture directory -> the paper it evaluates as


def fixtures(root: Path = FX) -> dict:
    """{path relative to FX: bytes} of every generated fixture of the papers present under `root` (the cards read
    from root/<paper>/method_card.approved.json, validated, in canonical form)."""
    sys.path.insert(0, str(REPO))
    from paperflow.repro import schema as S
    out = {}
    for paper, comps in COMPONENTS.items():
        src = Path(root) / paper / "method_card.approved.json"
        if not src.is_file():
            src = FX / paper / "method_card.approved.json"
        if not src.is_file():
            continue                                     # a public release tree without this paper's fixtures
        card = json.loads(src.read_text(encoding="utf-8"))
        errs = S.validate(card, "method_card")
        if errs:
            raise ValueError(f"{paper} card does not validate: {errs[:3]}")
        cb = blob(card)
        sha = hashlib.sha256(cb).hexdigest()
        out[f"{paper}/method_card.approved.json"] = cb
        out[f"{paper}/card_review.json"] = blob(review(sha))
        out[f"{paper}/matrix.json"] = blob(MATRICES[paper])
        out[f"{paper}/tree/method.yaml"] = manifest(PAPER_OF.get(paper, paper), sha, comps).encode("utf-8")
    return out


def check(root: Path = FX) -> list:
    """Fixtures that differ from the generator ([] when every one matches); papers whose directory is absent (a public
    release tree without the Liu data) are skipped."""
    bad = []
    for rel, data in sorted(fixtures(root).items()):
        p = Path(root) / rel
        if not p.is_file() or p.read_bytes() != data:
            bad.append(rel)
    return bad


def write(root: Path = FX) -> list:
    out = []
    for rel, data in sorted(fixtures(root).items()):
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        out.append(rel)
    return out


def write_frozen_K(root: Path = FX) -> str:
    sys.path[:0] = [str(REPO), str(REPO / "iescore")]
    import numpy as np
    from iesresults.adapters import barry_liu2016 as B
    doc = B.load_case()
    res, _ = B.solve_state(doc, "sincal_heat_only", friction="colebrook")
    K = np.asarray(res.heat_net.K_at(res.heat.m), dtype=float)
    sha = hashlib.sha256(K.astype("<f8").tobytes()).hexdigest()
    if sha != "8be798eb4d395aa55db6ff57544405c55e525e474ecd74c67702207d4839b64d":
        raise ValueError(f"Colebrook K of this host hashes to {sha}, not the registered vector (macOS bits)")
    obj = {"schema": "ai4r-s9-attack-frozen-K/1", "law": "colebrook", "state": "sincal_heat_only",
           "how": "iesresults.adapters.barry_liu2016.solve_state(doc, 'sincal_heat_only', friction='colebrook'); "
                  "heat_net.K_at(heat.m) (the S6 run setting frozen_K_barry), computed once on macOS",
           "pipe_ids": [str(p["id"]) for p in doc["network"]["heat"]["pipes"]],
           "K_Pa_s2_per_kg2": [float(v) for v in K], "sha256_float64_le": sha}
    (Path(root) / "liu2016_barry" / "frozen_K.json").write_bytes(blob(obj))
    return sha


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m paperflow.repro.tests.attacks.build_goldens", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="rewrite the fixtures (default: check only)")
    ap.add_argument("--frozen-k", action="store_true", help="also recompute frozen_K.json (needs iesresults)")
    a = ap.parse_args(argv)
    if a.write:
        for rel in write():
            print("wrote", rel)
    else:
        bad = check()
        for rel in bad:
            print("differs:", rel)
        if bad:
            return 1
        print("every golden fixture matches the generator")
    if a.frozen_k:
        print("frozen K", write_frozen_K())
    return 0


if __name__ == "__main__":
    sys.exit(main())
