"""Helpers of the evaluator tests: stage a toy round (kit, frozen tree, inputs) and run evaluate_round on it.

    w = stage(tmp_path, mode="scheme" | "fc", files={relpath: source}, policy_edit=fn, card_edit=fn)
    inp = inputs(w, **overrides)
    res = run(w, inp, name="r0")                       # ChildExecutor under the platform's isolation
"""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FX = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import toy_pack  # noqa: E402

from paperflow.repro.eval import evaluate as E  # noqa: E402
from paperflow.repro.eval import execute as EX  # noqa: E402
from paperflow.repro.eval import isolate as ISO  # noqa: E402
from paperflow.repro.kit import stage_kit  # noqa: E402

TOY = HERE / "toy"
GOOD_TREE = FX / "schema" / "kit" / "candidates" / "good" / "toy2026"
SEALED_DIR = TOY / "sealed"


def isolation():
    try:
        return ISO.detect("auto")
    except ISO.IsolationUnavailable:
        return None


def stage(tmp, mode: str = "scheme", files=None, policy_edit=None, card_edit=None, case_edit=None,
          ledger_edit=None) -> dict:
    tmp = Path(tmp)
    kit = tmp / "kit"
    if not kit.exists():
        stage_kit(kit, extra_packages={"ai4r_problems": FX / "schema" / "kit" / "toy_problems"})
    tree = tmp / "frozen" / "toy2026"
    if tree.exists():
        shutil.rmtree(tree)
    shutil.copytree(GOOD_TREE, tree, ignore=shutil.ignore_patterns("__pycache__"))
    if mode == "scheme":
        policy = json.loads((TOY / "policy_scheme.json").read_text(encoding="utf-8"))
        card_b = (FX / "schema" / "method_card.good.json").read_bytes()
    else:
        policy = json.loads((TOY / "policy_fc.json").read_text(encoding="utf-8"))
        card_b = (TOY / "card_fc.json").read_bytes()
        shutil.copyfile(TOY / "method_fc.yaml", tree / "method.yaml")
    if card_edit is not None:
        card = json.loads(card_b)
        card_edit(card)
        card_b = (json.dumps(card, indent=1) + "\n").encode()
        man = (tree / "method.yaml").read_text(encoding="utf-8")
        old = [l for l in man.splitlines() if l.startswith("card_sha256:")][0]
        (tree / "method.yaml").write_text(man.replace(old, "card_sha256: " + hashlib.sha256(card_b).hexdigest()),
                                          encoding="utf-8")
    if policy_edit is not None:
        policy_edit(policy)
    policy_b = (json.dumps(policy, indent=1) + "\n").encode()
    for rel, src in (files or {}).items():
        p = tree / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")
    case = json.loads((FX / "schema" / "case.good.json").read_text(encoding="utf-8"))
    if case_edit is not None:
        case_edit(case)
    case_b = (json.dumps(case, indent=1) + "\n").encode()
    ledger = json.loads((FX / "schema" / "ledger.good.json").read_text(encoding="utf-8"))
    if ledger_edit is not None:
        ledger_edit(ledger)
    ledger_b = (json.dumps(ledger, indent=1) + "\n").encode()
    return {"root": tmp, "kit": kit, "tree": tree, "policy_b": policy_b, "card_b": card_b, "case_b": case_b,
            "ledger_b": ledger_b}


def inputs(w: dict, **kw) -> E.EvalInputs:
    d = dict(paper_id="toy2026", run_id="toy-run", round=0, target="original", policy=json.loads(w["policy_b"]),
             policy_bytes=w["policy_b"], card=json.loads(w["card_b"]), card_bytes=w["card_b"],
             ledger=json.loads(w["ledger_b"]), ledger_bytes=w["ledger_b"], cases={"case.good.json": w["case_b"]},
             tree=w["tree"], kit_dir=w["kit"], pack=toy_pack.make_pack(),
             protocol=json.loads((TOY / "protocol_clean.json").read_text(encoding="utf-8")),
             seeds=(TOY / "seeds.json").read_bytes(), capability="codex_allowlist_probed")
    d.update(kw)
    return E.EvalInputs(**d)


def executor(w: dict, name: str, iso=None):
    ev = Path(w["root"]) / "eval" / name
    return ev, EX.ChildExecutor(ev, w["kit"], iso or isolation())


def run(w: dict, inp, name: str = "r0", iso=None, reveal=None):
    ev, ex = executor(w, name, iso)
    return E.evaluate_round(inp, ev, ex, reveal=reveal), ev


def by_id(verdict, cid, entry=None):
    return [c for c in verdict["checks"] if c["id"] == cid and (entry is None or c["entry"] == entry)]


def no_metamorphic(policy):
    policy["metamorphic"]["plan"] = [{"id": "M1", "kind": "load_scale", "params": {}, "binding": False}]


def only_proposed(policy):
    policy["matrix"] = [e for e in policy["matrix"] if e["component"] != "cnrm"]
    policy["claims"] = []


def lite(policy):
    """One binding entry; run it with seeds=None so no metamorphic case runs (M leaves NA)."""
    only_proposed(policy)


def copy_policy(p):
    return copy.deepcopy(p)
