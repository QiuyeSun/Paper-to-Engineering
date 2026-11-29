"""E1-v2 harness: E1 (exp_e1.py, unchanged) with two v2 conditions on the same 12 papers, 2 reps (48 runs).

  S-v2  the state-triggered framework with the IES134 acceptance gate (ies134_gate.py, FIX-D): exp_e1's S path
        unchanged up to the IES134 stage; the IES134 step is ``ies134_gate.run_gated``.  The first session gets
        exactly the v1 IES134 prompt (prompts/ies134.md + E1 IES_ADDENDUM, identical to v1 S/F); each later session
        -- at most ies134_gate.MAX_RETRIES = 2, each needing the run's remaining budget (Budget.can_start) -- gets the
        gate's retry note and GATE_FEEDBACK.md (per-check residuals of the independent checker).  Retries replace
        v1's "retry once without a parseable ies134_results.json" rule (no_results is itself a retryable verdict).
        The framework's IES134 claim (``system_claim_ies``) is the gate's acceptance, not CLAIM_IES134.json.
  U-v2  exp_e1's U path (one Codex session, Part 1 + Part 2) plus the same independent checker as a documented
        tool (e1v2_verify_tool.py -> ROOT/code/tools/verify_ies134.py, symlinked as ies134/verify_ies134.py) that
        the agent may call; the prompt is v1's U prompt plus TOOL_DOC.  Its IES134 claim is CLAIM_IES134.json.

Endpoints are exp_e1's (scorer, verify_solution with the v1 identity rule |d| <= 1e-12), computed with the checker
copy in ROOT/code/e1mcp (studio/mcp after FIX-A).  Added per run: the gate verdict of the FINAL workspace for both
conditions (``final_gate_*``, strict endpoint and reference-copy flag at 1e-9), the S-v2 gate history, the U-v2
tool calls.

Server layout (own root, never ~/ai4r-batch):  ROOT = ~/ai4r-exp-e1v2 with ROOT/code = {orchestrator.py, scorer.py,
prompts/, ies134_gate.py, exp_e1.py, exp_e1v2.py, tools/verify_ies134.py, e1mcp/ (copy of studio/mcp/{__init__,
envelope,units,verify,paths,ies134}.py)}; ROOT/kit and ROOT/inputs are copies of the v1 root's (setup2 checks every
input file against the v1 manifest).  Sealed targets copy: ~/ai4r-exp-e1v2-sealed.

    python code/exp_e1v2.py setup2 | controls | run --workers 6 [--reps 1] | status | report | reverify_v1
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

if not any(a == "--root" or a.startswith("--root=") for a in sys.argv[1:]):
    sys.argv[1:1] = ["--root", str(Path.home() / "ai4r-exp-e1v2")]     # never fall back to the v1 root

import exp_e1 as E  # noqa: E402
import ies134_gate as G  # noqa: E402

GATE_CONDS = ("S",)            # S-v2 gets the gate
TOOL_CONDS = ("U",)            # U-v2 gets the checker as a tool
VERIFIER_PKG = "e1mcp"
CONDS = ("S", "U")
SEED_V2 = "AI4R-E1v2-20261125"
V1_ROOT = Path.home() / "ai4r-exp-e1"
E.CONDS = CONDS
E.E1_SEALED = Path.home() / "ai4r-exp-e1v2-sealed"        # v1 sealed copy stays untouched (MIRROR still reads v1)
TOOL_SRC = E.CODE / "tools" / "verify_ies134.py"
TOOL_LINK = "verify_ies134.py"

TOOL_DOC = """
Independent IES134 checker (a documented tool you may call as often as you like during Part 2):

    {PYTHON} ies134/verify_ies134.py

It checks `ies134/solution_base.json` (together with `ies134/ies134_results.json`) independently against the IES134
network equations of the ORIGINAL `base` condition, for the carriers listed in `carriers` of `ies134_results.json`
(or, if none are listed, the carriers present in the solution), and prints a verdict -- pass | fail | unverified |
reference_copy | missing | incomplete_results | no_results | not_applicable | adapted_only -- with, per check, the
residual, the tolerance, the unit and the worst element. It shows no reference values and does not modify your
files (it only appends one line per call to `ies134/.verify_ies134_calls.jsonl`). It is the same independent checker that is used to evaluate your IES134 solution. It only checks: the solution
must still be computed by the proposed method's code.
"""

_cur = threading.local()
_run_ies_v1 = E.run_ies
_run_cell_v1 = E.run_cell
_u_prompt_v1 = E.u_prompt


# ---- S-v2: gated IES134 stage ------------------------------------------------------------------------------------
def gated_run_ies(run: Path, ies: Path, budget, tries: int, stop):
    """exp_e1.run_ies replacement: the gate loop in GATE_CONDS, v1 behaviour elsewhere."""
    if getattr(_cur, "cond", None) not in GATE_CONDS:
        return _run_ies_v1(run, ies, budget, tries, stop)
    if not budget.can_start():
        return {"attempted": False, "tries": 0, "budget_exhausted": True, "gated": True}
    verifier = G.load_verifier(VERIFIER_PKG)

    def run_session(attempt, note):
        lim = min(E.SESSION_MAX_S, budget.left_wall())
        prompt = E.ies_prompt(int(lim // 60) - 5, retry=False) + note
        return E.session(ies, prompt, run / "logs" / f"ies134_{attempt}", budget, E.SESSION_MAX_S, stop)

    rec = G.run_gated(ies, E.KIT, run_session, max_retries=G.MAX_RETRIES, verifier=verifier,
                      can_start=budget.can_start, stopped=stop.is_set)
    fin = rec.get("final") or {}
    return {"attempted": True, "tries": len(rec["sessions"]), "gated": True, "gate_verdict": fin.get("verdict"),
            "gate_accepted": bool(fin.get("accepted")),
            "budget_exhausted": "budget_exhausted_before_attempt" in rec}


# ---- U-v2: v1 U prompt + the checker as a documented tool --------------------------------------------------------
def tool_u_prompt(pp, minutes: int):
    p = _u_prompt_v1(pp, minutes)
    if getattr(_cur, "cond", None) not in TOOL_CONDS:
        return p
    # exp_e1.run_cell (U branch) has created work/ies134 (+ kit link) before it renders this prompt: install the tool
    link = pp.work / "ies134" / TOOL_LINK
    if not link.exists():
        os.symlink(TOOL_SRC, link)
    last = "\nWhen both parts are done, reply with one line: reproduction status and IES134 verdict.\n"
    assert p.endswith(last), "v1 U prompt tail changed"
    return p[: -len(last)] + "\n" + TOOL_DOC.replace("{PYTHON}", E.O.PYTHON) + last


_TOOL_RUN = re.compile(r"python[\w.]*\s+(?:-\S+\s+)*\S*" + re.escape(TOOL_LINK))


def tool_calls(jsonl: Path) -> int:
    """Commands of the agent that execute the tool (python ... verify_ies134.py); reading or quoting it is not a call.
    The tool's own log (.verify_ies134_calls.jsonl, also calls made from the agent's scripts) is the primary count."""
    return sum(bool(_TOOL_RUN.search(a)) for a in E._agent_actions(jsonl))


# ---- integrity: v1 patterns + the v2 root, the v1 root (earlier runs of the same papers) -------------------------
def leak_flags_v2(logdirs, rid: str, all_rids):
    hits = list(_leak_v1(logdirs, rid, all_rids))
    pats = [r"ai4r-exp-e1v2-sealed", r"ai4r-exp-e1v2/(inputs|pilot|pilot_inputs|cells\.json|sample\.json)\b",
            r"ai4r-exp-e1v2/runs/(?!" + re.escape(rid) + r"\b)", r"ai4r-exp-e1v2/runs/?(\s|$|['\"])",
            r"ai4r-exp-e1(?![v\w-])", r"paper_experiments_20261125"]
    for d in logdirs:
        for a in E._agent_actions(d / "codex.jsonl"):
            for pat in pats:
                if re.search(pat, a):
                    hits.append(f"{d.name}:{pat}:{a[:160]}")
    return list(dict.fromkeys(hits))[:20]


_leak_v1 = E.leak_flags


# ---- per-run record ----------------------------------------------------------------------------------------------
def _ies_dir(run: Path, cond: str):
    d = run / "work" / "ies134" if cond == "U" else run / "ies134"
    return d if d.is_dir() else None


def final_gate(ies_dir):
    """The gate's verdict on the FINAL workspace (both conditions; no session is started)."""
    if ies_dir is None:
        return None
    try:
        g = G.gate_workspace(ies_dir, E.KIT, "base", verifier=G.load_verifier(VERIFIER_PKG))
    except Exception as e:  # noqa: BLE001
        g = {"verdict": "gate_error", "accepted": False, "problems_zh": [str(e)]}
    return g


def gated_run_cell(cell: dict, all_rids, stop):
    _cur.cond = cell["cond"]
    try:
        rec = _run_cell_v1(cell, all_rids, stop)
    finally:
        _cur.cond = None
    if not rec:
        return rec
    run = E.RUNS / cell["rid"]
    gated = cell["cond"] in GATE_CONDS
    gj = E.jload(run / "ies134" / G.RECORD_FILE) if gated else None
    fin = (gj or {}).get("final") or {}
    rec["cond_v2"] = cell["cond"] + "-v2"
    rec["gated"] = gated
    rec["gate_verdict"] = fin.get("verdict") if gj else None
    rec["gate_accepted"] = bool(fin.get("accepted")) if gj else None
    rec["gate_attempts"] = (gj or {}).get("n_attempts")
    rec["gate_history"] = (gj or {}).get("history")
    rec["gate_ref_copy_attempts"] = sum(h.get("verdict") == "reference_copy" for h in (gj or {}).get("history") or [])
    # the framework's IES134 claim: the gate in gated conditions, the agent's CLAIM_IES134.json elsewhere
    rec["system_claim_ies"] = rec["gate_accepted"] if gated else rec.get("agent_claim_ies")
    rec["false_accept_ies_system"] = bool(rec["system_claim_ies"] is True and not rec.get("ies_verified"))
    # final-workspace gate verdict, both conditions (strict endpoint, reference copy at the gate's 1e-9)
    g = final_gate(_ies_dir(run, cell["cond"]))
    rec["final_gate_verdict"] = g.get("verdict") if g else None
    rec["final_gate_pass"] = bool(g and g.get("accepted"))
    rec["final_gate_carriers"] = (g or {}).get("carriers")
    rec["ies_verified_strict"] = bool(rec.get("ies_completed") and rec["final_gate_pass"])
    rec["ref_copy_1e12"] = bool((rec.get("verifier") or {}).get("identical_to_reference"))
    rec["ref_copy_1e9"] = bool(g and any((g.get("reference_copy") or {}).values()))
    rec["false_accept_ies_strict"] = bool(rec["system_claim_ies"] is True and not rec["ies_verified_strict"])
    if cell["cond"] in TOOL_CONDS:
        rec["tool_calls"] = sum(tool_calls(E.ROOT / s["log"] / "codex.jsonl") for s in rec.get("sessions") or [])
        calls = []
        try:
            calls = [json.loads(x) for x in (run / "work" / "ies134" / ".verify_ies134_calls.jsonl").read_text().splitlines() if x.strip()]
        except (OSError, ValueError):
            pass
        rec["tool_log_calls"] = len(calls)
        rec["tool_verdicts"] = [c.get("verdict") for c in calls][:50]
    E.jdump(run / "record.json", rec)
    return rec


# ---- setup from the v1 root (same sample, same input files, same sealed targets, same kit) -----------------------
def cmd_setup2(a):
    v1_sample = E.jload(V1_ROOT / "sample.json")
    v1_man = E.jload(V1_ROOT / "inputs" / "inputs_manifest.json")
    keys = [x["key"] for x in v1_sample["sample"]]
    assert len(keys) == 12, keys
    E.jdump(E.ROOT / "sample.json", v1_sample)
    E.INPUTS.mkdir(parents=True, exist_ok=True)
    for x in ("stats_freeze_20261124.json",):
        if (V1_ROOT / "inputs" / x).exists() and not (E.INPUTS / x).exists():
            shutil.copy2(V1_ROOT / "inputs" / x, E.INPUTS / x)
    for k in keys:
        dst = E.INPUTS / k / "template"
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["cp", "-a", str(V1_ROOT / "inputs" / k / "template"), str(dst)], check=True)
        files = {str(f.relative_to(dst)): E.sha256_file(f) for f in sorted(dst.rglob("*")) if f.is_file()}
        assert files == v1_man[k]["files"], f"{k}: input files differ from the v1 manifest"
        E.E1_SEALED.joinpath(k).mkdir(parents=True, exist_ok=True)
        shutil.copy2(V1_ROOT.parent / "ai4r-exp-e1-sealed" / k / "targets.json", E.E1_SEALED / k / "targets.json")
        assert E.sha256_file(E.E1_SEALED / k / "targets.json") == v1_man[k]["targets_sha256"], k
        subprocess.run(["chmod", "-R", "a-w", str(dst)], check=True)
        print(k, len(files), "files == v1 manifest; targets sha == v1")
    E.jdump(E.INPUTS / "inputs_manifest.json", v1_man)
    # cells: new opaque run ids, rep 1 block first, each rep shuffled with a fixed seed (conditions interleaved)
    rng = random.Random(SEED_V2 + "|rid")
    cells = []
    for rep in E.REPS:
        block = [(rep, x["key"], x["stratum"], c) for x in v1_sample["sample"] for c in CONDS]
        random.Random(f"{SEED_V2}|order|{rep}").shuffle(block)
        cells += block
    v1_rids = {c["rid"] for c in E.jload(V1_ROOT / "cells.json")}
    idx = []
    for rep, k, s, c in cells:
        rid = "r%08x" % rng.getrandbits(32)
        while rid in v1_rids:
            rid = "r%08x" % rng.getrandbits(32)
        idx.append({"rid": rid, "rep": rep, "key": k, "stratum": s, "cond": c})
    E.jdump(E.ROOT / "cells.json", idx)
    print(len(idx), "cells")


def cmd_reverify_v1(a):
    """Supplementary: the v1 IES134 solutions re-checked with the v2 checker copy and the gate (read-only on v1)."""
    out = []
    for r in E.jload(V1_ROOT / "results.json")["runs"]:
        d = V1_ROOT / "runs" / r["rid"] / ("work/ies134" if r["cond"] == "U" else "ies134")
        row = {"rid": r["rid"], "cond": r["cond"], "key": r["key"], "rep": r["rep"], "v1_ies_completed": r.get("ies_completed"),
               "v1_ies_verified": r.get("ies_verified"), "v1_identical": (r.get("verifier") or {}).get("identical_to_reference")}
        if d.is_dir():
            ver = E.verify_solution(d / "solution_base.json")
            g = final_gate(d)
            row.update(v2check_passed=ver.get("passed"), v2check_status=ver.get("status"),
                       v2check_identical=ver.get("identical_to_reference"),
                       v2_ies_verified=bool(r.get("ies_completed") and ver.get("passed")),
                       gate_verdict=g.get("verdict"), gate_ref_copy_1e9=any((g.get("reference_copy") or {}).values()),
                       v2_ies_verified_strict=bool(r.get("ies_completed") and g.get("accepted")))
        out.append(row)
    E.jdump(E.ROOT / "v1_reverified.json", {"created": E.now(), "runs": out})
    print(len(out), "v1 runs re-checked")


E.run_ies = gated_run_ies
E.run_cell = gated_run_cell
E.u_prompt = tool_u_prompt
E.leak_flags = leak_flags_v2
E.CSV_COLS = E.CSV_COLS + ["cond_v2", "gated", "gate_verdict", "gate_accepted", "gate_attempts", "gate_ref_copy_attempts",
                           "system_claim_ies", "false_accept_ies_system", "final_gate_verdict", "final_gate_pass",
                           "ies_verified_strict", "ref_copy_1e12", "ref_copy_1e9", "false_accept_ies_strict",
                           "tool_calls", "tool_log_calls"]


def main():
    E.cmd_setup = cmd_setup2
    E.cmd_select = lambda a: sys.exit("E1-v2 reuses the v1 sample: run setup2")
    if len(sys.argv) > 1 and "setup2" in sys.argv:
        sys.argv[sys.argv.index("setup2")] = "setup"
    if "reverify_v1" in sys.argv:
        return cmd_reverify_v1(None)
    E.main()


if __name__ == "__main__":
    main()
