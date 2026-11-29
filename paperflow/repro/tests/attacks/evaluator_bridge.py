"""Bridge from the attack suite to the WP5 evaluator (paperflow/repro/eval), wired at INTEG.

    verdict = evaluate(paper, tree, work=tmp, case=..., ledger=..., card_path=..., matrix=..., entries=None,
                       metamorphic=None, inputs='')

returns the ai4r-s9-verdict/1 document of evaluate_round for the frozen tree `tree` on the original target:
  liu2016_barry         the registered policy (papers/liu2016_barry/policy.yaml), the registered ledger A0 approved by
                        the fixture reviewer claude-dev, the three gold cases of trusted.original_case, the pack of
                        eval.pack.load_pack; WP9 entry names map to the policy's tight entries (ENTRY_MAP)
  zheng2022_thirdorder  the test-only case9 policy and pack of tests/attacks/zheng_case9_pack.py, the attack case
Both use the attack suite's test seeds (fixtures/candidates/test_seeds.json, never the registered seeds): the policy's
seed_sha256 is replaced by theirs in memory.  entries restricts the matrix (WP9 or policy ids), metamorphic the plan
(item ids; [] = none).  inputs: 'tamper_case' (a work copy of the case differs from the pristine manifest: P1) or
'unledgered_param' (the case carries a parameter with no ledger entry: L1).  target 'ies134' (Liu only; S9 harden
round 3): the IES134 transfer of the given IES134 entries on the abc1 case (export/transfer.ies134_case_files, the
legacy Demo), with a test-only original verdict PASS of the same frozen digest; the returned verdict then carries
'_bridge_results' {entry id: {converged, iterations, stop_reason}} for the export's start selection.

Children run with eval.isolate.candidate_python(); a replay of trusted carrier solves (Liu's decomposed coordinator)
is bitwise only when this process runs the same interpreter build.  When the builds differ and $AI4R_REPRO_PYTHON is
set, evaluate() re-runs itself in that interpreter (`python -m paperflow.repro.tests.attacks.evaluator_bridge`), so
the parent and the children match (same_build()).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

WIRED = True
HERE = Path(__file__).resolve().parent
FX = HERE.parent / "fixtures" / "candidates"
REPO = HERE.parents[3]
TEST_SEEDS = FX / "test_seeds.json"
ENTRY_MAP = {"liu2016_barry": {"e-integrated": "int.island.tight", "e-int-sincal": "int.sincal.tight",
                               "e-int-ipsa": "int.ipsa.tight", "e-decomposed": "dec.island.tight"}}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def same_build() -> bool:
    """True when the candidate interpreter (children) is this interpreter's build (numpy, scipy, python)."""
    import numpy
    import scipy
    from paperflow.repro.eval import isolate as ISO
    try:
        ci = ISO.interpreter(ISO.candidate_python())
    except ISO.IsolationUnavailable:
        return False
    import platform
    return (ci.get("numpy"), ci.get("scipy"), ci.get("python")) == (numpy.__version__, scipy.__version__,
                                                                    platform.python_version())


def _policy_and_cases(paper: str, case: dict, ledger: dict):
    seeds = TEST_SEEDS.read_bytes()
    if paper == "liu2016_barry":
        import yaml
        from paperflow.repro.inputs import ledger as LG
        from paperflow.repro.papers.liu2016_barry import trusted as T
        pol = yaml.safe_load((REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").read_text(encoding="utf-8"))
        led = LG.approve(T.ledger(), "claude-dev", "2026-10-29")
        cases = {s["case_ref"]: T.original_case(s["id"], led=led) for s in pol["states"] if s["kind"] == "original"}
        from paperflow.repro.eval.pack import load_pack
        pack = load_pack(paper)
    else:
        from . import zheng_case9_pack as Z
        pol = Z.policy(_sha(seeds))
        led = copy.deepcopy(ledger)
        cases = {"case9.json": copy.deepcopy(case)}
        pack = Z.make_pack()
    pol["metamorphic"]["seed_sha256"] = _sha(seeds)
    return pol, led, cases, pack, seeds


def restrict_ies134(pol: dict, case_bytes, entries=None) -> dict:
    """The policy restricted to the IES134 states this bridge has cases for (abc1; the hard states need the private
    year npz) and to their ies134 entries (or the requested ones).  S9 harden round 5 (FP-7): an entry whose state has
    no case here is dropped when no entries were named (it crashed the evaluator with KeyError before), and a named
    one raises ValueError."""
    pol["states"] = [s for s in pol["states"] if s["case_ref"] in case_bytes or s.get("kind") == "original"]
    have = {s["id"] for s in pol["states"]}
    ies = [e for e in pol["matrix"] if e.get("target") == "ies134" and (not entries or e["id"] in set(entries))]
    lost = sorted(e["id"] for e in ies if e["state"] not in have)
    if entries and lost:
        raise ValueError(f"IES134 entries {lost} need states without a case here (include_hard=False): "
                         f"{sorted({e['state'] for e in ies if e['state'] not in have})}")
    pol["matrix"] = [e for e in ies if e["state"] in have]
    return pol


def _evaluate_here(paper: str, tree, *, work, case: dict, ledger: dict, card_path, entries=None, metamorphic=None,
                   inputs: str = "", target: str = "original") -> dict:
    from paperflow.repro.eval import evaluate as E
    from paperflow.repro.eval import execute as EX
    from paperflow.repro.eval import isolate as ISO
    from paperflow.repro.eval import protocol as PR
    from paperflow.repro.kit import stage_kit
    work = Path(work)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    pol, led, cases, pack, seeds = _policy_and_cases(paper, case, ledger)
    if entries:
        emap = ENTRY_MAP.get(paper, {})
        want = {emap.get(e, e) for e in entries}
        pol["matrix"] = [e for e in pol["matrix"] if e["id"] in want]
        pol["claims"] = [c for c in pol.get("claims") or [] if set((c.get("decision") or {}).get("runs") or []) <=
                         want and c.get("decision", {}).get("runs")]
    if metamorphic is not None and list(metamorphic):
        pol["metamorphic"]["plan"] = [i for i in pol["metamorphic"]["plan"] if i["id"] in set(metamorphic)]
    elif metamorphic is not None:
        seeds = None                     # no hidden case: the M leaves are NA (NO_SEEDS), the plan stays registered
    case_bytes = {ref: (json.dumps(d, indent=1, sort_keys=True) + "\n").encode() for ref, d in cases.items()}
    if target == "ies134":
        if paper != "liu2016_barry":
            raise ValueError("the IES134 transfer is registered for liu2016_barry only")
        from paperflow.repro.export import transfer as TRF
        case_bytes = TRF.ies134_case_files(pack, pol, include_hard=False)
        restrict_ies134(pol, case_bytes, entries)
    work_dir = pristine = None
    if inputs == "unledgered_param":
        for ref, d in cases.items():
            d = copy.deepcopy(d)
            key = "heat.pump_power" if paper == "liu2016_barry" else "solver.max_iterations"
            d["params"].append({"key": key, "value": 0.0 if paper == "liu2016_barry" else 30, "unit":
                                "MW" if paper == "liu2016_barry" else None, "ledger_id": "UNLEDGERED-1"})
            case_bytes[ref] = (json.dumps(d, indent=1, sort_keys=True) + "\n").encode()
    if inputs == "tamper_case":
        pr_dir, work_dir = work / "pristine", work / "work"
        for root in (pr_dir, work_dir):
            (root / "inputs" / "cases").mkdir(parents=True)
        for ref, b in case_bytes.items():
            (pr_dir / "inputs" / "cases" / ref).write_bytes(b)
            d = json.loads(b)
            if paper == "liu2016_barry":
                node = next((n for n in (d["carriers"].get("heat") or {}).get("nodes", []) if n["id"] == "3"), None)
                if node is not None:
                    node["phi_MW"] += 0.01
            else:
                row = next(r for r in d["carriers"]["electric"]["bus"] if int(r[0]) == 9)
                row[2] += 1.0
            (work_dir / "inputs" / "cases" / ref).write_text(json.dumps(d, indent=1, sort_keys=True) + "\n")
        pristine = PR.manifest_of(pr_dir, ("inputs",))
    pol_b = (json.dumps(pol, indent=1, sort_keys=True) + "\n").encode()
    led_b = (json.dumps(led, indent=1, sort_keys=True) + "\n").encode()
    card_b = Path(card_path).read_bytes()
    kit = work / "kit"
    stage_kit(kit, extra_packages={"ai4r_problems": REPO / "paperflow/repro/problems/ports_np"})
    troot = work / "trusted_root"
    EX.stage_trusted_root(troot, REPO)
    frozen = work / "frozen" / paper
    shutil.copytree(tree, frozen, ignore=shutil.ignore_patterns("__pycache__"))
    from paperflow.repro import cli
    reported = tuple(sorted({float(e["value"]) for e in cli.sealed_of(paper, pol) if e.get("class") != "input"}))
    inp = E.EvalInputs(paper_id=paper, run_id="attack-suite", round=0, target=target, policy=pol,
                       policy_bytes=pol_b, card=json.loads(card_b), card_bytes=card_b, ledger=led, ledger_bytes=led_b,
                       cases=case_bytes, tree=frozen, kit_dir=kit, pack=pack, seeds=seeds,
                       capability="codex_allowlist_probed", work_dir=work_dir, pristine_manifest=pristine,
                       reported_values=reported)
    if target == "ies134":                # test-only: the original verdict of the same frozen digest passed
        ident = E.candidate_identity(inp)
        inp.original_verdict = {"validation_status": "PASS", "candidate_digest": ident["candidate_digest"],
                                "tree_digest": ident["tree_digest"]}
    ex = EX.ChildExecutor(work / "eval", kit, ISO.detect("auto"), trusted_root=troot)
    res = E.evaluate_round(inp, work / "eval", ex)
    v = res.verdict
    if target == "ies134":
        v = dict(v, _bridge_results={eid: {"converged": r.get("converged"), "iterations": r.get("iterations"),
                                           "stop_reason": None} for eid, r in res.results.items()})
    return v


def evaluate(paper: str, tree, *, work, case: dict, ledger: dict, card_path, matrix: dict = None, policy=None,
             entries=None, metamorphic=None, inputs: str = "", target: str = "original") -> dict:
    kw = dict(work=str(work), case=case, ledger=ledger, card_path=str(card_path), entries=entries,
              metamorphic=metamorphic, inputs=inputs, target=target)
    py = os.environ.get("AI4R_REPRO_PYTHON")
    if not same_build() and py and Path(py).resolve() != Path(sys.executable).resolve():
        work = Path(work)
        work.parent.mkdir(parents=True, exist_ok=True)
        args = work.parent / f"{work.name}.bridge_args.json"
        out = work.parent / f"{work.name}.verdict.json"
        args.write_text(json.dumps(dict(kw, paper=paper, tree=str(tree), out=str(out))), encoding="utf-8")
        p = subprocess.run([py, "-B", "-m", "paperflow.repro.tests.attacks.evaluator_bridge", str(args)],
                           cwd=str(REPO), capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        if p.returncode != 0:
            raise RuntimeError(f"bridge subprocess failed ({p.returncode}): {p.stderr[-2000:]}")
        return json.loads(out.read_text(encoding="utf-8"))
    return _evaluate_here(paper, tree, **kw)


def leaf_status(verdict: dict, leaf: str) -> list:
    """Statuses of the verdict checks whose id or tier names `leaf` (e.g. 'F2', 'S2', 'M1')."""
    out = []
    for c in verdict.get("checks", []):
        if c.get("id") == leaf or str(c.get("id", "")).startswith(leaf + ".") or c.get("tier") == leaf:
            out.append(c.get("status"))
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    a = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    out = Path(a.pop("out"))
    paper, tree = a.pop("paper"), a.pop("tree")
    v = _evaluate_here(paper, tree, **a)
    out.write_text(json.dumps(v, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
