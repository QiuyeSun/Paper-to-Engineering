"""WP10 orchestrator: `python -m paperflow.repro <command> --run <run id | run dir> [options]` (s9_design R1-R10).

Commands (each idempotent where it can be, each writes result/status.json):
  build     --paper ID --inputs gold|s8:<paper_params.json> [--figure-sheet F] [--paper-dir D] [--run-id ID]
  probe     [--backend codex|opencode|mock]                     R2 sandbox probe (result/probe.json)
  session   --stage card|fills|impl|repair [--round k] [--backend ...] [--mock-script F] [--model auto]
            [--effort low] [--timeout S]                         one agent session (result/sessions/<label>.json)
  approve   --what card|ledger|g4 --reviewer R [--date D] [--decision keep|park|reject] [--accept-findings]
            card: --decision approve (the default) approves the card byte-exact; --decision reject --notes F
            rejects it (s9_design R3): the harness check on pristine inputs is rerun, its findings (printed values
            removed) and the notes are staged as work/feedback/card_r<k>.json and recorded in
            contract/card_review_r<k>.json, k = the next card repair round (1..MAX_CARD_REPAIRS; one more
            rejection is refused); then `session --stage card --round k`
  reaudit   [--reason TEXT] [--date D] [--clear-outside LABEL:PATH ...]
                                                                 re-audits every recorded Codex session from its
                                                                 rollout with the current audit code (runner/
                                                                 reaudit.py; pass the session's --bench-dir values):
                                                                 the session record keeps audit_original, gains
                                                                 reaudit {date, reason, audit_code_sha256,
                                                                 rollout_sha256, changed, cleared_outside_paths, ...}
                                                                 and a recomputed ok; status.json follows when it
                                                                 describes that session; an outside path the
                                                                 session's own audit flagged is cleared only when
                                                                 named by --clear-outside (with --reason); refused,
                                                                 nothing written: exit 3 once the run is frozen or
                                                                 evaluated, when a rollout is missing or changed, when
                                                                 a flagged path would be cleared unnamed or another
                                                                 flag dropped; exit 2 with other markers than the
                                                                 session's, a --clear-outside that names no cleared
                                                                 path, or clearing without --reason
  freeze                                                         frozen/r<k> of work/methods/<paper_id>
  evaluate  [--target original|ies134] [--round k] [--isolation auto|bwrap|sandbox-exec|none] [--trusted-only]
            [--python P] [--force] [--again]                     R6 (original) / R8 (ies134) verdicts; --trusted-only
                                                                 re-judges the stored jobs into eval/r<k>/rejudge.json
                                                                 and eval/r<k>/rejudge/ (verdict + checks.jsonl, a
                                                                 directory side for compare)
  select                                                         R7 earliest round with PASS and F, M passing
  reveal                                                         R7 R tier + L3 once per digest (result/verdict.json)
  transfer                                                       = evaluate --target ies134 on the selected round
  export    [--to DIR]                                           R9 IES-Results packages (+ index.json)
  report                                                         result/report.json
  status                                                         prints result/status.json
  clean     --run ID                                             makes the run directory writable and removes it
                                                                 (only a run directly under the root; never inside
                                                                 the repository)
  compare   A B                                                  paperflow.repro.eval.compare on two verdicts or
                                                                 evaluation dirs (A7 cross-host consistency; exit 0
                                                                 consistent, 1 not, 2 usage)
Global: --root R (default $AI4R_REPRO_ROOT or ~/.cache/ai4r/paperflow/repro), --bench-dir D (repeatable; the leak
gate's benchmark directories, default all of cases/benchmarks), --json, --require-same-build.

Exit codes: 0 ok (a failed verdict is not an error), 2 usage, 3 integrity refusal (also a blocked stage), 4 environment
(no sandbox, probe failed, isolation unavailable, no metamorphic seeds), 5 evaluator error.
evaluate, reveal and transfer need the registered metamorphic seeds ($AI4R_S9_SEALED/<paper>/seeds.json whose sha256 is
policy.metamorphic.seed_sha256) when the policy registers a plan; without them they exit 4 (MATH-3).  select takes the
earliest round with validation PASS, no binding F1/F2 failure, every binding M check PASS and at least one binding
PASS per registered plan item; selected.json lists why earlier rounds were rejected.  Evaluation children never read
the sealed store, the sandbox root (other runs, this run's other zones), the repository or the literature pack
(child_hide, CONF-6); the repair feedback is scrubbed of sealed values, trusted root components and seeds (CONF-4).
The evaluator runs its candidate children with the interpreter --python | $AI4R_REPRO_PYTHON | this one; replays of
trusted carrier solves are bitwise only when this process and the children run the same interpreter build (R6, D1).
evaluate, reveal and transfer compare this process's build with the child's (runner/interp.py; recorded in
result/interpreter_check.json): when they differ and the policy has coordinator or iteration-scheme components (trusted
carrier solves or trusted problems), a warning goes to stderr and into status.json; --require-same-build makes it
exit 4 instead.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path
from typing import Mapping, Optional

from . import status as ST
from .runner import task as T

REPO = Path(__file__).resolve().parents[2]
PAPERS = Path(__file__).resolve().parent / "papers"
GOLD_REFERENCES = {"liu2016_barry": "barry_liu2016"}     # paperflow.read.references functions (never references.load:
#                                                          a non-adapter name globs every benchmark, the sealed one too)
EXIT_OK, EXIT_USAGE, EXIT_INTEGRITY, EXIT_ENV, EXIT_EVAL = 0, 2, 3, 4, 5


class CLIError(RuntimeError):
    def __init__(self, msg, code=EXIT_USAGE, stage=None, blockers=()):
        super().__init__(msg)
        self.code, self.stage, self.blockers = code, stage, list(blockers)


# ============================================================================================ helpers
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _jdump(doc) -> bytes:
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def _write(p: Path, doc) -> str:
    p.parent.mkdir(parents=True, exist_ok=True)
    data = _jdump(doc)
    p.write_bytes(data)
    return _sha(data)


def _read(p: Path):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def policy_of(paper_id: str) -> tuple:
    """(policy dict, policy bytes) of a registered paper pack (papers/<id>/policy.yaml)."""
    import yaml
    p = PAPERS / paper_id / "policy.yaml"
    if not p.is_file():
        raise CLIError(f"paper {paper_id!r} has no registered pack ({p})", EXIT_USAGE)
    b = p.read_bytes()
    return yaml.safe_load(b.decode("utf-8")), b


def pack_of(paper_id: str):
    from .eval.pack import load_pack
    return load_pack(paper_id)


def run_of(a) -> T.RunDir:
    if not a.run:
        raise CLIError("--run is required", EXIT_USAGE)
    p = Path(a.run)
    if not p.is_dir():
        p = Path(a.root or T.default_root()) / a.run
    run = T.RunDir(p)
    if not (run.logs / "build.json").is_file():
        raise CLIError(f"{run.path} is not a built run (no logs/build.json)", EXIT_USAGE)
    return run


def bench_dirs(a):
    return [Path(d).resolve() for d in a.bench_dir] if getattr(a, "bench_dir", None) else None


def gold_reference(paper_id: str) -> dict:
    from paperflow.read import references as REFS
    fn = GOLD_REFERENCES.get(paper_id)
    if fn is None:
        raise CLIError(f"no gold reference registered for {paper_id}", EXIT_USAGE)
    return getattr(REFS, fn)()


def gold_params(paper_id: str) -> dict:
    """The canonical parameter table of gold mode: the curated reference's items without the printed results and
    without its provenance block (a benchmark path is a leak-gate marker; the ledger carries the provenance)."""
    ref = gold_reference(paper_id)
    keep = ("format", "items", "aliases", "complete_families", "states")
    return {k: ref[k] for k in keep if k in ref}


def sealed_of(paper_id: str, policy: Mapping) -> list:
    """Sealed entries (runner/task.sealed_entries rows) for the gates: gold papers' printed results with the policy's
    published classes, else $AI4R_S9_SEALED/<id>/expected.json when present."""
    if paper_id in GOLD_REFERENCES:
        return T.sealed_entries(gold_reference(paper_id)["results"], policy)
    root = T.sealed_root()
    if root is not None and (root / paper_id / "expected.json").is_file():
        return T.sealed_entries(_read(root / paper_id / "expected.json"), policy)
    return []


def seeds_of(paper_id: str) -> Optional[bytes]:
    root = T.sealed_root()
    if root is not None and (root / paper_id / "seeds.json").is_file():
        return (root / paper_id / "seeds.json").read_bytes()
    return None


def metamorphic_plan(pol: Mapping) -> list:
    """The policy's registered metamorphic plan items (policy.metamorphic.plan)."""
    return list(((pol.get("metamorphic") or {}).get("plan")) or [])


def require_seeds(run, pol: Mapping, stage: str) -> Optional[bytes]:
    """MATH-3: the metamorphic seeds of a policy that registers a plan, else a blocked status and exit 4.  Without
    them every hidden check would be NA (NO_SEEDS) and nothing hidden would have run; seeds whose sha256 is not the
    registered seed_sha256 are refused the same way (an operator error on a fresh host or in a fresh shell)."""
    seeds = seeds_of(run.paper_id)
    if not metamorphic_plan(pol):
        return seeds
    want = (pol.get("metamorphic") or {}).get("seed_sha256")
    where = f"$AI4R_S9_SEALED/{run.paper_id}/seeds.json"
    msg = None
    if seeds is None:
        msg = (f"no metamorphic seeds: {where} is missing (AI4R_S9_SEALED "
               f"{'is unset' if T.sealed_root() is None else '= ' + str(T.sealed_root())}); the policy registers "
               f"{len(metamorphic_plan(pol))} binding hidden checks, which would all be NA")
    elif want and _sha(seeds) != want:
        msg = f"the metamorphic seeds in {where} do not match the registered seed_sha256"
    if msg:
        ST.write_status(run, stage, "blocked", blockers=[ST.blocker("metamorphic_seeds", "environment", msg)])
        raise CLIError(msg, EXIT_ENV)
    return seeds


def seed_secrets(seed_bytes: Optional[bytes]) -> tuple:
    """CONF-4: (byte spellings, numeric values) of the metamorphic seeds for the feedback scrub: the whole file plus
    each seed value of the JSON document as decimal and hex text (the scrub matches them in the serialized
    feedback) and as numbers (a leaf value equal to a seed becomes null)."""
    if not seed_bytes:
        return [], []
    spell, vals = [bytes(seed_bytes)], []
    try:
        doc = json.loads(bytes(seed_bytes).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return spell, vals

    def walk(x, depth=0):
        if depth > 20:
            return
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            vals.append(float(x))
            if float(x).is_integer():
                i = int(x)
                spell.extend([str(i).encode(), format(abs(i), "x").encode(), format(abs(i), "X").encode()])
        elif isinstance(x, str):
            spell.append(x.encode("utf-8"))
        elif isinstance(x, Mapping):
            for v in x.values():
                walk(v, depth + 1)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v, depth + 1)
    walk(doc)
    return list(dict.fromkeys(spell)), vals


def sealed_loader(paper_id: str):
    """The reveal's loader of a 'benchmark' sealed source: the pack's sealed_values when it has one (Liu: the S6
    benchmark gate values by published id), else the curated reference's results."""
    fn = pack_of(paper_id).extra("sealed_values")
    if fn is not None:
        return lambda pid: fn(pid)
    return lambda pid: gold_reference(pid)


# ============================================================================================ build
def trusted_module(paper_id: str):
    """paperflow.repro.papers.<paper_id>.trusted, or None."""
    import importlib
    try:
        return importlib.import_module(f"paperflow.repro.papers.{paper_id}.trusted")
    except ImportError:
        return None


def a0_start_specs(paper_id: str, ledger: Mapping, pack) -> dict:
    """The pack's registered A0 start and solver entries (trusted.STAGED_A0 keys of its ledger_A0.json with status
    assumption or calibrated) that a chained ledger lacks or holds as holes, as inputs.case.chained(assumptions=)
    specs: the chained mode registers the same A0 choices the gold mode stages."""
    tr = trusted_module(paper_id)
    keys = tuple(getattr(tr, "STAGED_A0", ()) or ()) if tr is not None else ()
    led_fn = pack.extra("ledger") if pack is not None else None
    if not keys or led_fn is None:
        return {}
    a0 = {e["key"]: e for e in led_fn().get("entries") or []}
    have = {e["key"]: e for e in ledger.get("entries") or []}
    specs = {}
    for k in keys:
        r, e = a0.get(k), have.get(k)
        if r is None or r.get("status") not in ("assumption", "calibrated"):
            continue
        if e is not None and e.get("status") != "missing":
            continue
        sp = {"status": r["status"], "value": r["value"], "unit": r.get("unit"), "range": r.get("range"),
              "rationale": (r.get("provenance") or {}).get("rationale") or f"{paper_id} A0 registration",
              "affects": list(r.get("affects") or [])}
        if r.get("class"):
            sp["class"] = r["class"]
        if r["status"] == "calibrated":
            sp["calibration_target"] = r.get("calibration_target")
        specs[k] = sp
    return specs


def stage_extras_into(paper_id: str, bundle: Mapping) -> list:
    """Merge the pack's staging_extras (the registered start S0 and the staged A0 parameters with the ledger ids of
    the bundle's own ledger) into every assembled case of a chained bundle; returns blockers when they cannot be
    formed.  Gold builds get the same through the pack's original_case hook."""
    tr = trusted_module(paper_id)
    fn = getattr(tr, "staging_extras", None) if tr is not None else None
    cases = bundle.get("cases") or {}
    if fn is None or not cases:
        return []
    try:
        ex = fn(bundle["ledger"])
    except Exception as e:                               # noqa: BLE001 - reported as a blocker
        return [ST.blocker("a0_start", "other", f"the registered start S0 and solver parameters cannot be staged "
                                                f"from the chained ledger: {type(e).__name__}: {e}"[:600])]
    for doc in cases.values():
        have = {p["key"] for p in doc.get("params") or []}
        doc["params"] = list(doc.get("params") or []) + [dict(p) for p in ex.get("params") or []
                                                         if p["key"] not in have]
        if ex.get("starts"):
            doc["starts"] = dict(ex["starts"])
    return []


def chained_inputs(paper_id: str, pp: Mapping, pack, **kw) -> tuple:
    """(bundle, blockers) of the chained input mode: inputs.case.chained, with the pack's A0 start entries registered
    in the chained ledger (a0_start_specs) and its staging_extras merged into the assembled cases, so the registered
    start and the solver parameters reach the candidate as in gold mode (LIU open issue)."""
    from .inputs import case as IC
    b = IC.chained(pp, paper_id=paper_id, **kw)
    specs = a0_start_specs(paper_id, b["ledger"], pack)
    if specs:
        b = IC.chained(pp, paper_id=paper_id, assumptions=specs, **kw)
    blockers = stage_extras_into(paper_id, b)
    b.setdefault("info", {})["a0_registered"] = sorted(specs)
    return b, blockers


def cmd_build(a) -> dict:
    pid = a.paper
    if not pid:
        raise CLIError("build needs --paper", EXIT_USAGE)
    pol, pol_b = policy_of(pid)
    pack = pack_of(pid)
    states = [s for s in pol.get("states") or [] if s.get("kind") == "original"]
    blockers, info = [], {"policy_sha256": _sha(pol_b)}
    if a.inputs == "gold":
        led = pack.extra("ledger")()
        oc = pack.extra("original_case")
        if oc is None:
            raise CLIError(f"pack {pid} has no original_case builder", EXIT_USAGE)
        cases = {s["case_ref"]: oc(s["id"], led=led) for s in states}
        params = gold_params(pid)
        ref = gold_reference(pid)
        info.update(mode="gold", reference=ref.get("reference"), built_from=ref.get("built_from"),
                    ledger_source=f"paperflow/repro/papers/{pid}/ledger_A0.json")
        mode, draft = "gold", led
    elif a.inputs.startswith("s8:"):
        from paperflow.read import score as SC
        pp_path = Path(a.inputs[3:])
        pp = _read(pp_path)
        sheet = _read(a.figure_sheet) if a.figure_sheet else None
        b, a0_blockers = chained_inputs(pid, pp, pack, figure_sheet=sheet, sheet_path=a.figure_sheet,
                                        allow_dev=bool(a.allow_dev_sheet))
        blockers += a0_blockers
        refs = {s["id"]: s["case_ref"] for s in states}
        cases = {refs[st]: doc for st, doc in (b.get("cases") or {}).items() if st in refs}
        params = SC.canonical_extraction(pp)
        for st, why in sorted((b.get("incomplete") or {}).items()):
            kind = "figure_sheet" if any("figure" in str(w) for w in why) else "source_request"
            blockers.append(ST.blocker(f"incomplete_{st}"[:96], kind, f"{st}: {'; '.join(map(str, why))[:500]}"))
        info.update(mode="chained", paper_params=str(pp_path), paper_params_sha256=_sha(pp_path.read_bytes()),
                    figure_sheet=a.figure_sheet, a0_registered=b["info"].get("a0_registered"))
        mode, draft = "chained", b["ledger"]
    else:
        raise CLIError("--inputs must be gold or s8:<paper_params.json>", EXIT_USAGE)
    from paperflow.read import task as RT
    held = {}
    if blind_of(pol):
        info["blind"] = check_blind_pack(pid, pol, a.paper_dir)
        info["run_type"] = "blind (results withheld from the agent; meeting 2026-11-04 T3)"
        hrefs = {s["case_ref"] for s in held_states(pol)}
        held = {r: d for r, d in cases.items() if r in hrefs}
        cases = {r: d for r, d in cases.items() if r not in hrefs}
        info["held_states"] = sorted(s["id"] for s in held_states(pol))
    paper = Path(a.paper_dir) if a.paper_dir else Path(RT.DEFAULT_PACK) / "papers" / pid / "mineru4"
    rec = T.build_run(pid, paper=paper, params=params, cases=cases, root=a.root, run_id=a.run_id, label=a.label or "",
                      inputs_mode=mode, policy=pol, sealed=sealed_of(pid, pol), bench_dirs=bench_dirs(a),
                      inputs_info=info)
    run = T.RunDir(rec["run_dir"], pid)
    for ref, doc in held.items():                     # trusted zone: the evaluator reads them, the agent never does
        hp = run.contract / HELD_CASES / ref          # same bytes as runner/task._write_json gives a staged case
        hp.parent.mkdir(parents=True, exist_ok=True)
        hp.write_bytes((json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=False) + "\n").encode("utf-8"))
    draft = dict(draft)
    draft["approved"] = None
    _write(run.contract / "ledger_draft.json", draft)
    (run.logs / "policy.yaml").write_bytes(pol_b)
    ST.write_status(run, "build", "blocked" if blockers else "passed", blockers=blockers,
                    artifacts={"params": {"path": "work/inputs/params.canonical.json", "sha256": rec["params_sha256"]}},
                    message=f"built {run.run_id}: next 'probe' then 'session --stage card'")
    return {"run_id": run.run_id, "run_dir": str(run.path), "cases": sorted(rec["cases"]), "gates_ok": True}


# ============================================================================================ probe / session
def cmd_probe(a) -> dict:
    from .runner import run as RUN
    run = run_of(a)
    rec = RUN.probe(run, a.backend, bench_dirs=bench_dirs(a))
    ok = rec.get("ok")
    if a.backend == "mock" or ok:
        ST.write_status(run, "probe", "passed", artifacts={"probe": {"path": "result/probe.json"}},
                        message=f"capability {rec.get('capability')}")
    else:
        ST.write_status(run, "probe", "blocked", blockers=[ST.blocker("sandbox_probe", "environment",
                        f"sandbox probe failed: {((rec.get('sandbox_probe') or {}).get('failed') or rec.get('error'))}")])
        raise CLIError("sandbox probe failed", EXIT_ENV)
    return {"ok": ok, "capability": rec.get("capability"),
            "failed": (rec.get("sandbox_probe") or {}).get("failed")}


def cmd_session(a) -> dict:
    from .runner import run as RUN
    run = run_of(a)
    pol, _ = policy_of(run.paper_id)
    script = _read(a.mock_script) if a.mock_script else None
    try:
        rec = RUN.run_session(run, a.stage, backend=a.backend, model=a.model, effort=a.effort, timeout_s=a.timeout,
                              round_k=a.round, mock_script=script, sealed=sealed_of(run.paper_id, pol), policy=pol,
                              bench_dirs=bench_dirs(a), allow_unconfined=bool(a.allow_unconfined))
    except RUN.StageBlocked as e:
        ST.write_status(run, a.stage, "blocked", blockers=[ST.blocker(b.get("id", "blocked"), b.get("kind", "other"),
                        b.get("message", ""), b.get("command")) for b in (getattr(e, "blockers", None) or [])],
                        message=str(e))
        raise CLIError(str(e), EXIT_INTEGRITY)
    except T.IntegrityError as e:          # the gates on work/ (leak, sealed, solved) or the kit, before any model call
        bid = "sandbox_gate" if str(e).startswith("sandbox gate failed") else "integrity"
        ST.write_status(run, a.stage, "blocked", blockers=[ST.blocker(bid, "integrity", str(e))],
                        message=f"no session: {e}")
        raise CLIError(f"integrity: {e}", EXIT_INTEGRITY)
    f = RUN.status_fields(rec)
    ST.write_status(run, f["stage"], f["state"], blockers=f["blockers"], artifacts=f["artifacts"], usage=f["usage"])
    if rec.get("exec_status") == "ENV_ERROR":
        raise CLIError(f"session {rec['label']}: {rec.get('status')}", EXIT_ENV)
    return {"label": rec["label"], "ok": rec.get("ok"), "exec_status": rec.get("exec_status"),
            "capability": rec.get("capability"), "artifact_ok": (rec.get("artifact") or {}).get("ok")}


# ============================================================================================ approve
def _approval(run, what: str, data: bytes, reviewer: str, date: str, **extra) -> dict:
    doc = {"schema": T.APPROVAL_ID, "what": what, "run_id": run.run_id, "paper_id": run.paper_id,
           "sha256": _sha(data), "reviewer": reviewer, "date": date}
    doc.update(extra)
    return doc


LEDGER_FILE = "ledger_A0.approved.json"
REDACTED = "[redacted]"
BLIND_WITHHELD = "[withheld in a blind run: the text refers to reported results or the reference solution]"
BLIND_TEXT_RX = re.compile(r"fitted|golden|reference solution|converged|calibrat|reported|result|sincal|ipsa|"
                           r"iteration|evaluat|adapter|staged|trusted|corner|"
                           r"\b(?:C\d|AGREE|M\d|S\d|L3|XM|J\.path)\b", re.I)
# input-provenance notes ("Table 4", "Fig. 10 labels") stay; the figures and tables that carry results are named per
# paper in the blind spec (result_refs) and withheld through blind_rx()


def blind_of(pol: Optional[Mapping]) -> Optional[dict]:
    """The policy's blind-run switch (meeting 2026-11-04, T3): {spec: <file in papers/<id>/>} or None."""
    b = (pol or {}).get("blind_pack")
    return b if isinstance(b, Mapping) and b.get("spec") else None


HELD_CASES = "held_cases"


def held_states(pol: Optional[Mapping]) -> list:
    """States a blind run withholds from the agent until its code is frozen (policy states[*].stage post_freeze)."""
    if not blind_of(pol):
        return []
    return [s for s in (pol or {}).get("states") or [] if s.get("stage") == "post_freeze"]


def blind_rx(result_refs=()):
    """BLIND_TEXT_RX plus the paper's result figures/tables (e.g. 'Fig. 12'), matched with flexible spacing and an
    optional panel letter."""
    refs = [r"\s*".join(re.escape(t) for t in str(r).replace(".", ". ").split()) + r"(?!\d)" for r in result_refs]
    if not refs:
        return BLIND_TEXT_RX
    return re.compile(BLIND_TEXT_RX.pattern + "|" + "|".join(refs), re.I)


def blind_scrub(x, rx=None):
    """A blind run's ledger view: free text that mentions results, result figures, the reference solution, the
    evaluator or calibration is replaced by BLIND_WITHHELD (values, units, statuses and ranges are untouched)."""
    rx = rx or BLIND_TEXT_RX
    if isinstance(x, str):
        return BLIND_WITHHELD if rx.search(x) else x
    if isinstance(x, list):
        return [blind_scrub(v, rx) for v in x]
    if isinstance(x, dict):
        return {k: blind_scrub(v, rx) for k, v in x.items()}
    return x


def blind_result_refs(pid: str, pol: Mapping) -> list:
    """The result figures/tables the registered blind spec names (spec.result_refs), [] without a blind switch."""
    b = blind_of(pol)
    if not b:
        return []
    from .runner import blindpack as BP
    return list(BP.load_spec(PAPERS / pid / b["spec"]).get("result_refs") or [])


def check_blind_pack(pid: str, pol: Mapping, paper_dir) -> dict:
    """A blind run must build from a blind pack made with the registered spec: blind_manifest.json in paper_dir,
    its spec_sha256 equal to the registered spec's, its output hashes equal to the files that will be staged."""
    from .runner import blindpack as BP
    b = blind_of(pol)
    if paper_dir is None:
        raise CLIError("this policy registers a blind pack: build needs --paper-dir <blind pack>", EXIT_USAGE)
    d = Path(paper_dir)
    mp = BP.manifest_path(d)
    if not mp.is_file() or (d / "blind_manifest.json").exists():
        raise CLIError(f"{d}: no {mp.name} next to it, or a manifest inside it (not a blind pack)", EXIT_INTEGRITY)
    man = _read(mp)
    spec = BP.load_spec(PAPERS / pid / b["spec"])
    want = BP.sha256_text(json.dumps(spec, sort_keys=True, ensure_ascii=False))
    if man.get("spec_sha256") != want:
        raise CLIError("the blind pack was not made with the registered spec", EXIT_INTEGRITY)
    for name, sha in (man.get("outputs") or {}).items():
        if _sha((d / name).read_bytes()) != sha:
            raise CLIError(f"blind pack file {name} differs from its manifest", EXIT_INTEGRITY)
    imgs = sorted(p.name for p in (d / "images").glob("*")) if (d / "images").is_dir() else []
    if imgs != sorted(man.get("images") or {}) or any(_sha((d / "images" / n).read_bytes()) != man["images"][n]
                                                      for n in imgs):
        raise CLIError("blind pack images differ from its manifest", EXIT_INTEGRITY)
    extra = sorted(p.name for p in d.iterdir() if p.name not in ("full.md", "pages.md", "images"))
    if extra:
        raise CLIError(f"blind pack holds files that are not staged text: {extra}", EXIT_INTEGRITY)
    if man["residual_scan"].get("sealed_value_hits_unaccepted"):
        raise CLIError("the blind pack still carries unaccepted sealed values", EXIT_INTEGRITY)
    return {"manifest_sha256": _sha(mp.read_bytes()), "spec_sha256": want, "counts": man.get("counts"),
            "exposures": [e.get("token") for e in man.get("exposures") or []]}


def agent_ledger(led: Mapping, markers, blind: bool = False, held=(), result_refs=()) -> dict:
    """The agent's view of the approved ledger (work/inputs/ledger_A0.json): every value, unit, status, class and
    range as approved, with the evaluator-side references removed: gate ids in 'affects' dropped, a calibration
    target naming a benchmark gate replaced, and benchmark markers in provenance text redacted (INTEG: the registered
    ledger names S6 gate ids and data traps, which the leak gate refuses in an agent-visible file).  The approval
    block keeps reviewer and date; its sha256 belongs to the full ledger, kept in contract/ for the evaluator."""
    import copy as _copy
    marks = [m for m in markers if m]

    def red(x):
        if isinstance(x, str):
            for m in marks:
                if m in x:
                    x = x.replace(m, REDACTED)
            return x
        if isinstance(x, list):
            return [red(v) for v in x]
        if isinstance(x, dict):
            return {k: red(v) for k, v in x.items()}
        return x
    view = _copy.deepcopy(dict(led))
    if held:                                          # a held state's ledger entries go with its case file
        view["entries"] = [e for e in view.get("entries") or []
                           if not any(f"[{h}]" in str(e.get("key", "")) for h in held)]
    rx = blind_rx(result_refs) if blind else None
    if blind:                                         # top-level free text (notes, provenance) follows the scrub
        for k in list(view):
            if k not in ("entries", "approved", "version", "schema", "paper_id"):
                view[k] = blind_scrub(view[k], rx)
    for e in view.get("entries") or []:
        e["affects"] = [] if blind else [g for g in e.get("affects") or [] if not any(m in g for m in marks)]
        ct = e.get("calibration_target")
        if isinstance(ct, str) and any(m in ct for m in marks):
            e["calibration_target"] = "reported result (redacted)"
        for k in list(e):
            if k not in ("ledger_id", "key", "value", "unit", "status", "class", "range", "affects",
                         "calibration_target"):
                e[k] = blind_scrub(red(e[k]), rx) if blind else red(e[k])
        if blind and e.get("calibration_target") is not None:
            e["calibration_target"] = "withheld in a blind run"
    ap = view.get("approved") or {}
    view["approved"] = {k: ap[k] for k in ("reviewer", "date") if k in ap}
    return view


def stage_original_jobs(run, pol: Mapping, pack, card: Mapping, ledger: Mapping, *, bench=None) -> dict:
    """inputs/jobs/<entry>.json of every binding original entry (dev_check runs them), with component entries
    'manifest:<component id>' (dev_check resolves them from the candidate's method.yaml)."""
    from .eval import jobs as JB
    comps = [c["id"] for c in card.get("components") or [] if c.get("role") == "proposed"]
    manifest = {"components": [{"id": c, "entry": f"manifest:{c}"} for c in comps]}
    refs = {s["id"]: s["case_ref"] for s in pol.get("states") or []}
    jobs = {}
    for e in JB.plan(pol, "original"):
        if e["component"] not in comps:
            continue
        ref = refs[e["state"]]
        p = run.pristine / "inputs" / "cases" / ref
        if not p.is_file():
            continue
        cb = p.read_bytes()
        case_doc = json.loads(cb.decode("utf-8"))
        pc = (pol.get("components") or {}).get(e["component"]) or {}
        spec = dict(pack.job_spec(e, pc, case_doc, pol) or {}) if pack.has("job_spec") else {}
        jobs[e["id"]] = JB.build_job(policy=pol, entry=e, card=card, ledger=ledger, manifest=manifest,
                                     case_doc=case_doc, case_ref=ref, spec=spec,
                                     job_id=f"{run.paper_id}-{e['id']}", case_sha256=_sha(cb))
    if jobs:
        T.stage_jobs(run, jobs, bench_dirs=bench)
    return jobs


def cmd_approve(a) -> dict:
    run = run_of(a)
    pol, _ = policy_of(run.paper_id)
    date = a.date or today()
    if not a.reviewer:
        raise CLIError("approve needs --reviewer", EXIT_USAGE)
    if a.what == "card":
        from .runner import run as RUN
        decision = a.decision or "approve"
        if decision not in ("approve", "reject"):
            raise CLIError("--decision approve|reject for --what card", EXIT_USAGE)
        p = run.work / "out" / "method_card.json"
        if p.is_symlink() or (os.path.lexists(p) and T.linked_component(p, run.work) is not None):
            ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card", "integrity",
                            "work/out/method_card.json is a symbolic link (or lies under one): never staged")])
            raise CLIError("the method card is a symbolic link", EXIT_INTEGRITY)
        if not p.is_file():
            ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card", "other",
                            "work/out/method_card.json is missing: run 'session --stage card' first")])
            raise CLIError("no method card to approve", EXIT_INTEGRITY)
        data = p.read_bytes()
        if decision == "reject":
            return reject_card(a, run, pol, data, date)
        chk = RUN.check_artifact(run, "card", sealed=sealed_of(run.paper_id, pol), policy=pol)
        codes = chk.get("error_codes") or ([] if chk.get("ok") else ["UNREADABLE"])
        if codes and not a.accept_findings:
            ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_review", "card_review",
                            f"cardcheck on the pristine inputs reports {codes}: fix the card, or approve with "
                            "--accept-findings after reviewing them", f"python -m paperflow.repro approve --what card "
                            f"--reviewer {a.reviewer} --accept-findings --run {run.run_id}")])
            raise CLIError(f"cardcheck findings {codes}", EXIT_INTEGRITY)
        review = _approval(run, "card", data, a.reviewer, date, cardcheck={"ok": bool(chk.get("ok")),
                           "error_codes": codes}, accepted_findings=codes if codes else [])
        T.stage_card_approval(run, data, review, bench_dirs=bench_dirs(a))
        ST.write_status(run, "approve", "passed", artifacts={"card": {"path": "work/inputs/method_card.approved.json",
                        "sha256": _sha(data)}}, message="card approved: next 'approve --what ledger'")
        return {"approved": "card", "sha256": _sha(data), "findings_accepted": codes}
    if a.what == "ledger":
        from .inputs import ledger as LG
        card_p = run.pristine / "inputs" / "method_card.approved.json"
        if not card_p.is_file():
            ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_review", "card_review",
                            "approve the method card first", f"python -m paperflow.repro approve --what card "
                            f"--reviewer R --run {run.run_id}")])
            raise CLIError("the card is not approved", EXIT_INTEGRITY)
        draft_p = run.contract / "ledger_draft.json"
        draft = _read(draft_p)
        errs = LG.check(dict(draft, approved=None))
        if errs:
            raise CLIError(f"ledger draft does not check: {errs[:3]}", EXIT_INTEGRITY)
        led = LG.approve(dict(draft), a.reviewer, date)
        full_sha = _write(run.contract / LEDGER_FILE, led)            # the evaluator's ledger (trusted zone)
        view = agent_ledger(led, T.benchmark_markers(bench_dirs(a)), blind=bool(blind_of(pol)),
                            held=[s["id"] for s in held_states(pol)], result_refs=blind_result_refs(run.paper_id, pol))
        T.stage_ledger(run, view, bench_dirs=bench_dirs(a))
        jobs = stage_original_jobs(run, pol, pack_of(run.paper_id), _read(card_p), led, bench=bench_dirs(a))
        ST.write_status(run, "approve", "passed", artifacts={"ledger": {"path": f"contract/{LEDGER_FILE}",
                        "sha256": full_sha}, "ledger_view": {"path": "work/inputs/ledger_A0.json",
                        "sha256": _sha((run.work / "inputs" / "ledger_A0.json").read_bytes())}},
                        message=f"ledger A0 approved; {len(jobs)} original jobs staged: next 'session --stage impl'")
        return {"approved": "ledger", "entries_sha256": led["approved"].get("sha256"), "jobs": sorted(jobs)}
    if a.what == "g4":
        if a.decision not in ("keep", "park", "reject"):
            raise CLIError("--decision keep|park|reject is required for g4", EXIT_USAGE)
        doc = {"schema": "ai4r-s9-g4/1", "run_id": run.run_id, "paper_id": run.paper_id, "decision": a.decision,
               "reviewer": a.reviewer, "date": date}
        _write(run.result / "g4_decision.json", doc)
        ST.write_status(run, "approve", "passed", message=f"G4 decision {a.decision}")
        return doc
    raise CLIError(f"--what {a.what!r}", EXIT_USAGE)


def reject_card(a, run, pol: Mapping, data: bytes, date: str) -> dict:
    """approve --what card --decision reject --notes F: the reviewer's rejection that opens card repair round k
    (s9_design R3; runner/card_review.py).  The harness check reruns on the pristine inputs with the registered policy
    and the sealed printed results; its errors, scrubbed of printed values and benchmark markers, and the notes are
    staged as work/feedback/card_r<k>.json (the notes gate, card_review.notes_problems, and then the staging gates
    refuse notes that hold a printed result in any spelling, a sealed value, a line of the reference implementation or
    a benchmark name: nothing is recorded then), and the rejection is recorded in contract/card_review_r<k>.json.
    Refused: a missing --notes file, an approved card, a rejection beyond MAX_CARD_REPAIRS, and a rejection k >= 2
    before card repair round k-1 has run (card_review.round_ran, the rule the session gate uses)."""
    from .runner import card_review as CR
    from .runner import run as RUN
    session_cmd = f"python -m paperflow.repro session --stage card --round {{k}} --run {run.run_id}"
    if not a.notes:
        raise CLIError("--decision reject needs --notes FILE (the reviewer's reasons; the agent reads them)",
                       EXIT_USAGE)
    try:
        notes = CR.read_notes(a.notes)
    except ValueError as e:
        raise CLIError(str(e), EXIT_USAGE)
    if (run.contract / "card_review.json").exists():
        ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_approved", "other",
                        "the method card is already approved (contract/card_review.json): a rejection after the "
                        "approval is refused")])
        raise CLIError("the method card is already approved", EXIT_INTEGRITY)
    done = CR.rejection_rounds(run)
    k = (max(done) if done else 0) + 1
    if k > RUN.MAX_CARD_REPAIRS:
        msg = (f"the card was rejected {len(done)} times (rounds {done}): at most {RUN.MAX_CARD_REPAIRS} card repair "
               "sessions (s9_design R3); approve a card (with --accept-findings after reviewing them) or stop the run")
        ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_repairs_exhausted", "card_review", msg,
                        f"python -m paperflow.repro approve --what card --reviewer {a.reviewer} --run {run.run_id}")])
        raise CLIError(msg, EXIT_INTEGRITY)
    if k > 1 and not CR.round_ran(run, k - 1):            # the one rule of the session side (card_review.round_ran)
        msg = (f"card repair round {k - 1} has not run yet (no session with the feedback of "
               f"{CR.rejection_name(k - 1)}, or one that ended in ENV_ERROR): run it before rejecting the card again "
               f"({run.contract.name}/{CR.rejection_name(k - 1)} is the open rejection)")
        ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_repair_pending", "card_review", msg,
                        session_cmd.format(k=k - 1))])
        raise CLIError(msg, EXIT_INTEGRITY)
    sealed = sealed_of(run.paper_id, pol)
    # the notes gate (card_review.notes_problems) before anything is staged: the shared gates skip numbers of fewer
    # than 3 significant digits (an iteration count) and know no reference code
    bad = CR.notes_problems(notes, sealed=sealed, paper_id=run.paper_id)
    if bad:
        msg = (f"the reviewer's notes of round {k} fail the notes gate, nothing was recorded: rewrite them and reject "
               "again (no printed result in any spelling, short numbers too, where a number right after Eq., Sec., "
               "Fig., Table, p. or Ref. is a reference; no line of the reference implementation); "
               f"{len(bad)} problem(s): {'; '.join(bad[:4])}")
        ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_feedback_gate", "integrity", msg)])
        raise CLIError(msg, EXIT_INTEGRITY)
    chk = RUN.check_artifact(run, "card", sealed=sealed, policy=pol, detail=True)
    codes = chk.get("error_codes") or ([] if chk.get("ok") else ["UNREADABLE"])
    errors = list(chk.get("errors") or [])
    if not errors and not chk.get("ok"):                  # not JSON, or not a regular file: one finding says why
        errors = [{"code": "UNREADABLE", "path": "$", "message": str(chk.get("error") or "the card cannot be read")}]
    card_sha = _sha(data)
    doc, scrubbed = CR.card_feedback(errors, notes, round_k=k, paper_id=run.paper_id, card_sha256=card_sha,
                                     sealed=sealed, markers=T.benchmark_markers(bench_dirs(a)))
    try:
        T.stage_card_feedback(run, k, doc, sealed=sealed, bench_dirs=bench_dirs(a))
    except T.IntegrityError as e:
        g = getattr(e, "report", None) or {}
        where = sorted({h["path"] for h in (g.get("sealed") or {}).get("hits") or []}
                       | {h[0] for h in (g.get("leak") or {}).get("marker_hits") or []}
                       | {h["path"] for h in (g.get("solved") or {}).get("hits") or []})
        msg = (f"the card feedback of round {k} fails the sandbox gates (files {where[:5]}): the reviewer's notes "
               "must not hold printed results, sealed values or benchmark names; rewrite them and reject again "
               "(nothing was recorded)")
        ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_feedback_gate", "integrity", msg)])
        raise CLIError(f"{msg}: {e}", EXIT_INTEGRITY)
    fb_sha = _sha((run.work / CR.feedback_rel(k)).read_bytes())
    rec = CR.rejection_record(run, round_k=k, card_sha256=card_sha, reviewer=a.reviewer, date=date,
                              cardcheck_ok=bool(chk.get("ok")), error_codes=codes, findings=doc["findings"],
                              n_findings=doc["n_findings"], notes=notes, feedback_sha256=fb_sha)
    rec_sha = _write(CR.rejection_path(run, k), rec)
    ST.write_status(run, "approve", "blocked", blockers=[ST.blocker("card_repair", "card_review",
                    f"card rejected by {a.reviewer} ({doc['n_findings']} check findings"
                    f"{': ' + ', '.join(codes) if codes else ''}; reviewer's notes): card repair round {k} of "
                    f"{RUN.MAX_CARD_REPAIRS} is next", session_cmd.format(k=k))],
                    artifacts={"card_feedback": {"path": f"work/{CR.feedback_rel(k)}", "sha256": fb_sha},
                               "card_rejection": {"path": f"contract/{CR.rejection_name(k)}", "sha256": rec_sha}},
                    message=f"card rejected: next 'session --stage card --round {k}'")
    return {"rejected": "card", "round": k, "sha256": card_sha, "error_codes": codes,
            "feedback": f"work/{CR.feedback_rel(k)}", "rejection": f"contract/{CR.rejection_name(k)}",
            "findings": doc["findings"], "n_findings": doc["n_findings"], "scrubbed": scrubbed}


# ============================================================================================ reaudit
def cmd_reaudit(a) -> dict:
    """Re-audit the run's recorded Codex sessions (runner/reaudit.py).  A refusal writes nothing, status.json
    included; after a re-audit status.json is rewritten from run.status_fields of the latest session record, as
    `session` writes it, only when that session was re-audited and status.json still describes its stage.
    --clear-outside LABEL:PATH (repeatable) names an outside path of session LABEL's own audit that the operator
    checked and lets the re-audit clear (runner/reaudit.py)."""
    from .runner import reaudit as RA
    from .runner import run as RUN
    clear = {}
    for item in getattr(a, "clear_outside", None) or []:
        label, sep, path = str(item).partition(":")
        if not sep or not label.strip() or not path.strip():
            raise CLIError(f"--clear-outside {item!r}: expected LABEL:PATH (e.g. impl:/outcome.json)", EXIT_USAGE)
        clear.setdefault(label.strip(), []).append(path.strip())
    run = run_of(a)
    try:
        res = RA.reaudit_run(run, bench_dirs=bench_dirs(a), reason=a.reason, date=a.date or today(),
                             clear_outside=clear)
    except RA.ReauditRefused as e:
        raise CLIError(f"reaudit refused: {e}", EXIT_USAGE if e.usage else EXIT_INTEGRITY)
    latest = res["latest"]
    cur = ST.read_status(run) or {}
    rewritten = bool(res["latest_reaudited"] and cur.get("stage") == latest.get("stage"))
    if rewritten:
        ra = latest.get("reaudit") or {}
        f = RUN.status_fields(latest)
        msg = (f"re-audited {latest.get('label')} ({'changed' if ra.get('changed') else 'unchanged'}): outside "
               f"paths {len(ra.get('outside_paths_original') or [])} -> {len(ra.get('outside_paths') or [])}, concat "
               f"fragments {len(ra.get('concat_fragments') or [])}, cleared by --clear-outside "
               f"{len(ra.get('cleared_outside_paths') or [])}, ok {ra.get('ok_original')} -> {ra.get('ok')}"
               + (f"; reason: {a.reason}" if a.reason else ""))
        ST.write_status(run, f["stage"], f["state"], blockers=f["blockers"], artifacts=f["artifacts"],
                        usage=f["usage"], message=msg)
    return {"sessions": res["sessions"], "skipped": res["skipped"], "audit_code_sha256": res["audit_code_sha256"],
            "workdir": res["workdir"], "markers_sha256": res["markers_sha256"], "status_rewritten": rewritten,
            "status": (ST.read_status(run) or {}).get("state")}


# ============================================================================================ freeze
def cmd_freeze(a) -> dict:
    from .runner import freeze as FZ
    run = run_of(a)
    rec = FZ.freeze(run)
    k = rec.get("round")
    ST.write_status(run, "freeze", "passed", artifacts={"frozen": {"path": f"frozen/r{k}",
                    "sha256": rec.get("candidate_digest")}}, message=f"frozen r{k}: next 'evaluate'")
    return {"round": k, "candidate_digest": rec.get("candidate_digest"), "s1_ok": rec.get("s1_ok"),
            "files": rec.get("files")}


# ============================================================================================ evaluate
def frozen_rounds(run) -> list:
    out = []
    for d in sorted(run.frozen.glob("r*")):
        if d.is_dir() and d.name[1:].isdigit():
            out.append(int(d.name[1:]))
    return sorted(out)


def protocol_record(run) -> dict:
    """The runner's session records in the shape eval/protocol.py reads (logs/protocol.json).  Each session's audit
    also says whether it was re-audited (`reaudit`, runner/reaudit.py): reaudited, the concat fragments, and for a
    re-audited session outside_paths_original and the reaudit record; P3 itself reads outside_paths (eval is frozen),
    so these fields are what makes a re-audit visible next to it."""
    from .runner import reaudit as RA
    from .runner import run as RUN
    sessions = []
    for rec in RUN.session_records(run):
        tam = rec.get("inputs_tampered") or {}
        changed = sorted(set(tam.get("changed") or []) | set(tam.get("missing") or []) | set(tam.get("added") or []))
        audit = rec.get("audit") or {}
        rows = audit.get("rows") or []
        sessions.append({
            "stage": rec.get("stage"), "label": rec.get("label"), "network": rec.get("network"),
            "probe": None if rec.get("probe") is None or rec.get("backend") == "mock"
            else {"passed": bool((rec.get("probe") or {}).get("ok"))},
            "audit": dict({"web_search_events": sum(int(r.get("web_events") or 0) for r in rows),
                           "network_events": sum(int(r.get("network_events") or 0) for r in rows),
                           "outside_paths": [p for r in rows for p in (r.get("outside_paths") or [])],
                           "markers": [m for r in rows for m in (r.get("markers") or [])]},
                          **RA.protocol_fields(rec)),
            "contract": {"before": {p: "pristine" for p in changed}, "after": {p: "changed" for p in changed}},
            "scope": {"before": {}, "after": {p: "written" for p in rec.get("scope_violations") or []},
                      "allowed": ["work"]},
            "capability": rec.get("capability"), "exec_status": rec.get("exec_status")})
    gates = (run.build.get("gates") or {})
    leak = gates.get("leak") or {}
    sealed = gates.get("sealed") or {}
    doc = {"schema": "ai4r-s9-protocol/1", "run_id": run.run_id, "sessions": sessions,
           "leak": {"ok": bool(gates.get("ok", True)), "identical_files": leak.get("identical_files") or [],
                    "marker_hits": leak.get("marker_hits") or [], "sealed_hits": sealed.get("hits") or []}}
    return doc


def capability_of(run) -> str:
    from .runner import run as RUN
    caps = [r.get("capability") for r in RUN.session_records(run) if r.get("stage") in ("impl", "repair")]
    caps = [c for c in caps if c]
    if not caps:
        return "none"
    order = ("unconfined", "bwrap_probed", "codex_allowlist_probed")
    return min(caps, key=lambda c: order.index(c) if c in order else -1)


def _stage_kit(ev_dir: Path, run) -> Path:
    from .kit import verify_kit
    kit = ev_dir / "kit"
    bad = verify_kit(run.pristine / "kit")
    if bad:
        raise CLIError(f"the pristine kit differs from its SHA256SUMS: {bad[:5]}", EXIT_INTEGRITY)
    if not kit.exists():
        shutil.copytree(run.pristine / "kit", kit, ignore=shutil.ignore_patterns("__pycache__"))
    elif verify_kit(kit):
        raise CLIError(f"the evaluation kit {kit} differs from its SHA256SUMS", EXIT_INTEGRITY)
    return kit


def _trusted_root(ev_dir: Path) -> Path:
    from .eval import execute as EX
    d = ev_dir / "trusted_root"
    if not d.exists() or not any(d.iterdir()):
        EX.stage_trusted_root(d, REPO)
    return d


def eval_inputs(run, *, target: str, round_k: int, cases: Optional[dict] = None, original_verdict=None):
    from .eval import evaluate as E
    from .eval import protocol as PR
    from .runner import freeze as FZ
    pid = run.paper_id
    fz = run.frozen / f"r{round_k}"
    bad = FZ.verify_frozen(fz)
    if bad:
        raise CLIError(f"frozen round r{round_k} differs from its SHA256SUMS: {bad[:5]}", EXIT_INTEGRITY)
    try:                          # P4: the verdict's candidate_digest is FREEZE.json's, = sha256(SHA256SUMS)
        FZ.candidate_digest_of(fz)
    except T.IntegrityError as e:
        raise CLIError(f"frozen round r{round_k}: {e}", EXIT_INTEGRITY)
    pol, pol_b = policy_of(pid)
    card_b = (run.pristine / "inputs" / "method_card.approved.json").read_bytes()
    lp = run.contract / LEDGER_FILE
    led_b = (lp if lp.is_file() else run.pristine / "inputs" / "ledger_A0.json").read_bytes()
    if cases is None:
        cases = {p.name: p.read_bytes() for p in sorted((run.pristine / "inputs" / "cases").glob("*.json"))}
        hd = run.contract / HELD_CASES                # blind runs: post-freeze states, judged on the frozen code
        cases.update({p.name: p.read_bytes() for p in sorted(hd.glob("*.json"))} if hd.is_dir() else {})
    proto = protocol_record(run)
    _write(run.logs / "protocol.json", proto)
    sealed = sealed_of(pid, pol)
    reported = tuple(sorted({float(e["value"]) for e in sealed if e.get("class") != "input"}))
    pm = PR.manifest_of(run.pristine, ("inputs", "kit"))
    return E.EvalInputs(paper_id=pid, run_id=run.run_id, round=int(round_k), target=target, policy=pol,
                        policy_bytes=pol_b, card=json.loads(card_b), card_bytes=card_b, ledger=json.loads(led_b),
                        ledger_bytes=led_b, cases=cases, tree=fz / "methods" / pid, kit_dir=None, pack=pack_of(pid),
                        protocol=proto, work_dir=run.work, pristine_manifest=pm, reported_values=reported,
                        seeds=seeds_of(pid), capability=capability_of(run),
                        assumption_set=json.loads(led_b).get("version", "A0"), original_verdict=original_verdict)


def child_hide(run) -> list:
    """CONF-6: paths an evaluation child must never read, passed to ChildExecutor as `hide` (on macOS denied in the
    sandbox-exec profile before the child's own read roots are re-allowed; on Linux the bwrap child starts from an
    empty root anyway): the sealed store, the sandbox root with every run (this run's other zones included), the
    repository and the literature pack, those that exist."""
    from paperflow.read import task as RT
    cand = [T.sealed_root(), Path(run.path).parent, REPO, Path(RT.DEFAULT_PACK)]
    out = []
    for p in cand:
        if p is not None and Path(p).exists() and str(p) not in out:
            out.append(str(p))
    return out


def _executor(ev_dir: Path, kit: Path, a, *, trusted_only: bool = False, run=None):
    from .eval import execute as EX
    from .eval import isolate as ISO
    from .eval import evaluate as E
    if trusted_only:
        return EX.StoredExecutor(ev_dir)
    try:
        iso = ISO.detect(getattr(a, "isolation", None) or "auto")
    except (ISO.IsolationUnavailable, ISO.UntrustedRefused) as e:
        raise CLIError(f"isolation: {e}", EXIT_ENV)
    hide = child_hide(run if run is not None else T.RunDir(Path(ev_dir).resolve().parents[1]))
    child = EX.ChildExecutor(ev_dir, kit, iso, python=getattr(a, "python", None), trusted_root=_trusted_root(ev_dir),
                             hide=hide)
    if (ev_dir / "jobs.jsonl").is_file():           # resume: completed jobs are reused (hash-verified)
        return E.HybridExecutor(EX.StoredExecutor(ev_dir), child)
    return child


def feedback_secrets(run, inp, pol, root_values=()):
    """The feedback scrub's secrets: sealed values and tokens, the trusted root components the evaluator collected
    (EvalResult.root_values) and every metamorphic seed (CONF-4)."""
    from .eval import feedback as FB
    from .eval import published as PB
    sealed = sealed_of(run.paper_id, pol)
    spell, seed_vals = seed_secrets(getattr(inp, "seeds", None))
    return FB.Secrets(sealed_values=[float(e["value"]) for e in sealed if e.get("class") != "input"] + seed_vals,
                      sealed_tokens=PB.sealed_tokens(sealed), root_values=[float(v) for v in root_values or ()],
                      seeds=spell)


def _feedback(run, checks, round_k: int, inp, pol, root_values=(), bench=None) -> Optional[str]:
    from .eval import feedback as FB
    sec = feedback_secrets(run, inp, pol, root_values)
    entries = [e["id"] for e in pol.get("matrix") or [] if e.get("target") == "original"]
    status_only = FB.STATUS_ONLY_BLIND if blind_of(pol) else ()
    try:
        doc = FB.build_feedback(checks, round=round_k + 1, secrets=sec, entries=entries, status_only=status_only)
    except ValueError as e:                              # the scrub found a secret it cannot null: no feedback
        ST.write_status(run, "evaluate", "blocked", blockers=[ST.blocker("feedback_scrub", "integrity", str(e)[:600])])
        raise CLIError(f"feedback refused: {e}", EXIT_INTEGRITY)
    p = run.eval / f"r{round_k}" / "feedback.json"
    _write(p, doc)
    if round_k + 1 <= 2:
        T.stage_feedback(run, round_k + 1, doc, bench_dirs=bench)
        return f"work/feedback/r{round_k + 1}.json"
    return None


TRUSTED_KINDS = ("coordinator", "iteration_scheme")      # components judged on trusted carrier solves or problems


def build_check(a, run, stage: str) -> list:
    """D1: compare this process's interpreter build (the trusted parent) with the evaluator child's.  Writes
    result/interpreter_check.json.  Returns the status notes (a warning, also printed on stderr) when the builds differ
    and the policy has coordinator or iteration-scheme components; with --require-same-build that case writes a
    blocked status and exits 4 (EXIT_ENV)."""
    from .runner import interp as IP
    pol, _ = policy_of(run.paper_id)
    kinds = sorted({str((c or {}).get("kind")) for c in (pol.get("components") or {}).values()} & set(TRUSTED_KINDS))
    parent = IP.current()
    child_py = IP.evaluator_child(getattr(a, "python", None))
    child = IP.describe(child_py)
    same = IP.same_build(parent, child)
    required = bool(getattr(a, "require_same_build", False))
    rec = {"schema": "ai4r-s9-interpreter-check/1", "stage": stage, "parent": parent, "child": child,
           "same_build": same, "differences": IP.differences(parent, child), "trusted_kinds": kinds,
           "required": required, "at": T.now_utc()}
    _write(run.result / "interpreter_check.json", rec)
    if same or not kinds:
        return []
    note = (f"interpreter build: the evaluator parent {parent['executable']} and the candidate children {child_py} "
            f"differ ({'; '.join(rec['differences'])}); replays of trusted solves of the {', '.join(kinds)} "
            f"components are bitwise only on one build (run the CLI with ${IP.PYTHON_ENV})")
    if required:
        ST.write_status(run, stage, "blocked", blockers=[ST.blocker("interpreter_build", "environment", note)])
        raise CLIError(note + " [--require-same-build]", EXIT_ENV)
    print("WARNING: " + note, file=sys.stderr)
    return [note]


def write_rejudge_dir(ev_dir: Path, res) -> Path:
    """eval/r<k>/rejudge/{verdict.json, checks.jsonl} of a --trusted-only re-judge: a directory side for
    `compare eval/r<k> eval/r<k>/rejudge`, so compare matches the F2 replay deviations of checks.jsonl (not only the
    verdicts' F2 ratios).  It holds no jobs/, so compare checks no stored states for it.  Returns the directory."""
    from .eval import verdict as VD
    rj = Path(ev_dir) / "rejudge"
    rj.mkdir(parents=True, exist_ok=True)
    for name in ("verdict.json", "checks.jsonl"):
        if (rj / name).exists():
            (rj / name).unlink()
    VD.write_checks(rj / "checks.jsonl", res.checks)
    (rj / "verdict.json").write_bytes(res.verdict_bytes)
    return rj


def cmd_evaluate(a) -> dict:
    from .eval import evaluate as E
    run = run_of(a)
    pol, _ = policy_of(run.paper_id)
    target = a.target or "original"
    if target == "ies134":
        return cmd_transfer(a)
    rounds = frozen_rounds(run)
    if not rounds:
        ST.write_status(run, "evaluate", "blocked", blockers=[ST.blocker("freeze", "other", "nothing frozen yet",
                        f"python -m paperflow.repro freeze --run {run.run_id}")])
        raise CLIError("no frozen round", EXIT_INTEGRITY)
    k = int(a.round) if a.round is not None else rounds[-1]
    ev_dir = run.eval / (f"r{k}-again" if a.again else f"r{k}")
    vp = ev_dir / "verdict.json"
    if vp.is_file() and not (a.force or a.trusted_only):
        v = _read(vp)
        return {"round": k, "reused": True, "exec_status": v["exec_status"],
                "validation_status": v["validation_status"], "conclusion": v["conclusion"]}
    notes = build_check(a, run, "evaluate")
    require_seeds(run, pol, "evaluate")
    if a.force and ev_dir.exists() and not a.trusted_only:
        shutil.rmtree(ev_dir)
    ev_dir.mkdir(parents=True, exist_ok=True)
    ST.write_status(run, "evaluate", "running", message=f"evaluating r{k}", notes=notes)
    kit = _stage_kit(ev_dir, run)
    inp = eval_inputs(run, target="original", round_k=k)
    inp.kit_dir = kit
    try:
        if a.trusted_only:
            res = E.rejudge(inp, ev_dir, write=False)
        else:
            res = E.evaluate_round(inp, ev_dir, _executor(ev_dir, kit, a, run=run))
    except E.IntegrityError as e:
        ST.write_status(run, "evaluate", "blocked", blockers=[ST.blocker("integrity", "integrity", str(e))])
        raise CLIError(f"integrity: {e}", EXIT_INTEGRITY)
    v = res.verdict
    out = {"round": k, "exec_status": v["exec_status"], "validation_status": v["validation_status"],
           "conclusion": v["conclusion"], "qualifier": v.get("qualifier"), "verdict_sha256": _sha(res.verdict_bytes),
           "isolation": v["isolation"]}
    if a.trusted_only:
        from .eval import verdict as VD
        stored = _read(vp) if vp.is_file() else None
        out["same_core_as_stored"] = None if stored is None else VD.core(stored) == VD.core(v)
        _write(ev_dir / "rejudge.json", {"verdict": v, "same_core_as_stored": out["same_core_as_stored"]})
        out["rejudge_dir"] = write_rejudge_dir(ev_dir, res).relative_to(run.path).as_posix()
    elif a.again:
        first = run.eval / f"r{k}" / "verdict.json"
        out["identical_to_first"] = first.is_file() and first.read_bytes() == res.verdict_bytes
        _write(run.result / "rerun_check.json", {"round": k, "identical": out["identical_to_first"],
                                                  "sha256": out["verdict_sha256"]})
    else:
        fb = _feedback(run, res.checks, k, inp, pol, root_values=getattr(res, "root_values", None) or (),
                       bench=bench_dirs(a))
        out["feedback"] = fb
    ST.write_status(run, "evaluate", "passed", artifacts={"verdict": {"path": str(vp.relative_to(run.path)),
                    "sha256": out["verdict_sha256"]}},
                    message=f"r{k}: {v['exec_status']} / {v['validation_status']} / {v['conclusion']}", notes=notes)
    if notes:
        out["warnings"] = notes
    return out


# ============================================================================================ select / reveal
M_LEAVES = ("M1", "M2", "M3", "M4")


def selection_problems(v: Mapping, plan=None) -> list:
    """Why a verdict cannot be selected ([] = it can; s9_design R7: validation PASS with F and M passing, the M tier
    binding for selection).  F: no binding F1/F2 failure.  M (MATH-3): every binding M check PASS (a FAIL, and an NA
    such as NO_SEEDS, SEED_MISMATCH or START_NOT_INJECTABLE, are not passing), and each binding item of the
    registered plan has at least one binding PASS (on the tight original entries, where the evaluator runs them)."""
    out = []
    if v.get("validation_status") != "PASS":
        out.append(f"validation {v.get('validation_status')}")
    passed: dict = {}
    for c in v.get("checks") or []:
        if not c.get("binding"):
            continue
        leaf = str(c["id"]).split(".")[0].split(":")[0]
        if leaf in ("F1", "F2") and c.get("status") == "FAIL":
            out.append(f"{c['id']} FAIL ({c.get('entry')})")
        if leaf in M_LEAVES or c.get("tier") == "M":
            if c.get("status") == "PASS":
                passed[leaf] = passed.get(leaf, 0) + 1
            else:
                out.append(f"{c['id']} {c.get('status')} {c.get('label') or ''} ({c.get('entry')})".replace("  ", " "))
    for item in plan or []:
        if item.get("binding", True) and not passed.get(str(item.get("id"))):
            out.append(f"{item.get('id')}: no binding PASS")
    return list(dict.fromkeys(out))


def _passes_selection(v: Mapping, plan=None) -> bool:
    return not selection_problems(v, plan)


def cmd_select(a) -> dict:
    run = run_of(a)
    pol, _ = policy_of(run.paper_id)
    plan = metamorphic_plan(pol)
    cands = []
    for k in frozen_rounds(run):
        vp = run.eval / f"r{k}" / "verdict.json"
        if vp.is_file():
            cands.append((k, _read(vp), vp.read_bytes()))
    if not cands:
        raise CLIError("no evaluated round", EXIT_INTEGRITY)
    rejected = {}
    sel = None
    for k, v, b in cands:
        probs = selection_problems(v, plan)
        if not probs:
            sel = (k, v, b)
            break
        rejected[f"r{k}"] = probs[:20]
    if sel is None:
        k, v, b = cands[-1]
        doc = {"selected": None, "record_round": k, "reason": "no round reached validation PASS with F and M passing",
               "verdict_sha256": _sha(b), "rejected": rejected}
        _write(run.result / "selected.json", doc)
        ST.write_status(run, "select", "failed", message="no round selected; the last round is judged for the record "
                        "and never exported")
        return doc
    k, v, b = sel
    doc = {"selected": k, "candidate_digest": v["candidate_digest"], "verdict_sha256": _sha(b),
           "validation_status": v["validation_status"], "conclusion": v["conclusion"]}
    if rejected:
        doc["rejected"] = rejected
    _write(run.result / "selected.json", doc)
    ST.write_status(run, "select", "passed", message=f"selected r{k}: next 'reveal'")
    return doc


def _selected(run) -> int:
    p = run.result / "selected.json"
    if not p.is_file():
        raise CLIError("no selection: run 'select' first", EXIT_INTEGRITY)
    d = _read(p)
    if d.get("selected") is None:
        raise CLIError("no round was selected (no PASS with F and M passing)", EXIT_INTEGRITY)
    return int(d["selected"])


def cmd_reveal(a) -> dict:
    from .eval import evaluate as E
    from .eval import execute as EX
    from .eval import published as PB
    run = run_of(a)
    k = _selected(run)
    notes = build_check(a, run, "reveal")
    require_seeds(run, policy_of(run.paper_id)[0], "reveal")
    ev_dir = run.eval / f"r{k}"
    kit = _stage_kit(ev_dir, run)
    inp = eval_inputs(run, target="original", round_k=k)
    inp.kit_dir = kit
    rv = E.Reveal(run.result, loader=sealed_loader(run.paper_id), env=dict(os.environ),
                  rejudge=bool(a.trusted_only))
    try:
        if a.trusted_only:
            res = E.evaluate_round(inp, ev_dir, EX.StoredExecutor(ev_dir), reveal=rv, write=False)
        else:
            stored = EX.StoredExecutor(ev_dir)
            child = _executor(ev_dir, kit, a, run=run)
            child = child.child if isinstance(child, E.HybridExecutor) else child
            res = E.evaluate_round(inp, ev_dir, E.HybridExecutor(stored, child), reveal=rv)
    except PB.RevealRefused as e:
        ST.write_status(run, "reveal", "blocked", blockers=[ST.blocker("reveal_once", "integrity", str(e))])
        raise CLIError(str(e), EXIT_INTEGRITY)
    except E.IntegrityError as e:
        raise CLIError(f"integrity: {e}", EXIT_INTEGRITY)
    v = res.verdict
    if a.trusted_only:                                   # a re-judge of the revealed verdict from stored outputs
        from .eval import verdict as VD
        stored = _read(run.result / "verdict.json") if (run.result / "verdict.json").is_file() else None
        same = None if stored is None else VD.core(stored) == VD.core(v)
        _write(run.result / "reveal_rejudge.json", {"verdict": v, "same_core_as_stored": same})
        return {"round": k, "validation_status": v["validation_status"], "conclusion": v["conclusion"],
                "same_core_as_stored": same, "isolation": v["isolation"]}
    ST.write_status(run, "reveal", "passed", artifacts={"verdict": {"path": "result/verdict.json",
                    "sha256": _sha(res.verdict_bytes)}},
                    message=f"revealed: {v['validation_status']} / {v['conclusion']}", notes=notes)
    return {"round": k, "validation_status": v["validation_status"], "conclusion": v["conclusion"],
            "qualifier": v.get("qualifier"), "published": len(v.get("published") or []),
            "verdict_sha256": _sha(res.verdict_bytes)}


# ============================================================================================ transfer
def ies134_cases(run, pol: Mapping, pack) -> dict:
    from .export import transfer as TR
    return TR.ies134_case_files(pack, pol)


def cmd_transfer(a) -> dict:
    from .eval import evaluate as E
    run = run_of(a)
    pol, _ = policy_of(run.paper_id)
    pack = pack_of(run.paper_id)
    if not (pol.get("ies134") or {}).get("applicable", True):
        doc = {"conclusion": "METHOD_NOT_APPLICABLE"}
        _write(run.result / "ies134" / "not_applicable.json", doc)
        return doc
    k = _selected(run)
    ovp = run.result / "verdict.json"
    if not ovp.is_file():
        ovp = run.eval / f"r{k}" / "verdict.json"
    ov = _read(ovp)
    ev_dir = run.eval / "ies134"
    vp = run.result / "ies134" / "verdict.json"
    if vp.is_file() and not a.force:
        v = _read(vp)
        return {"reused": True, "validation_status": v["validation_status"], "conclusion": v["conclusion"]}
    notes = build_check(a, run, "transfer")
    require_seeds(run, pol, "transfer")
    if a.force and ev_dir.exists():
        shutil.rmtree(ev_dir)
    ev_dir.mkdir(parents=True, exist_ok=True)
    cases = ies134_cases(run, pol, pack)
    for ref, b in cases.items():
        (ev_dir / "cases").mkdir(exist_ok=True)
        (ev_dir / "cases" / ref).write_bytes(b)
    kit = _stage_kit(ev_dir, run)
    inp = eval_inputs(run, target="ies134", round_k=k, cases=cases, original_verdict=ov)
    inp.kit_dir = kit
    try:
        res = E.evaluate_round(inp, ev_dir, _executor(ev_dir, kit, a, run=run))
    except E.IntegrityError as e:
        ST.write_status(run, "transfer", "blocked", blockers=[ST.blocker("integrity", "integrity", str(e))])
        raise CLIError(f"integrity: {e}", EXIT_INTEGRITY)
    (run.result / "ies134").mkdir(parents=True, exist_ok=True)
    vp.write_bytes(res.verdict_bytes)
    v = res.verdict
    from .export import transfer as TR
    _write(run.result / "ies134" / "degeneracy.json", TR.degeneracy_record(pack))
    ST.write_status(run, "transfer", "passed", artifacts={"ies134_verdict": {"path": "result/ies134/verdict.json",
                    "sha256": _sha(res.verdict_bytes)}},
                    message=f"IES134: {v['validation_status']} / {v['conclusion']}", notes=notes)
    return {"validation_status": v["validation_status"], "conclusion": v["conclusion"], "cases": sorted(cases),
            "verdict_sha256": _sha(res.verdict_bytes)}


# ============================================================================================ export
def cmd_export(a) -> dict:
    from .export import export as X
    run = run_of(a)
    out_root = Path(a.to) if a.to else run.result / "packages"
    recs = X.export_run(run, out_root, overwrite=bool(a.force))
    ok = all(r["valid"] for r in recs) and bool(recs)
    # a package that was not written (e.g. an IES134 target that is NOT_EVALUATED) has no path: listed in the
    # message, not as an artifact (status.json requires a path string)
    arts = {r["name"]: {k: v for k, v in (("path", r.get("path")), ("sha256", r.get("package_sha256")))
                        if isinstance(v, str)} for r in recs if isinstance(r.get("path"), str)}
    missing = sorted(r["name"] for r in recs if not isinstance(r.get("path"), str))
    ST.write_status(run, "export", "passed" if ok else "failed", artifacts=arts,
                    message=f"{len(recs)} packages" + ("" if ok else " (see result/packages/index.json)")
                    + (f"; not written: {', '.join(missing)}" if missing else ""))
    return {"packages": recs}


# ============================================================================================ report / status
def cmd_report(a) -> dict:
    from . import report as RP
    run = run_of(a)
    doc = RP.build_report(run)
    sha = _write(run.result / "report.json", doc)
    ST.write_status(run, "report", "passed", artifacts={"report": {"path": "result/report.json", "sha256": sha}},
                    usage=doc.get("usage_total"), message="report written")
    return {"report": str(run.result / "report.json"), "sha256": sha, "targets": doc.get("targets")}


def cmd_status(a) -> dict:
    run = run_of(a)
    return ST.read_status(run) or {"state": "pending", "message": "no status yet"}


# ============================================================================================ clean
_LEFTOVER_PREFIXES = (".probe_canary_", ".probe_w_", ".ai4r_probe_")


def clean_target(run_arg: str, root_arg=None) -> Path:
    """The run directory `clean` may remove, or CLIError: --run is a run id under the root (never resolved against
    the working directory) or an absolute path; the directory must be a real directory (not a symbolic link) directly
    under the sandbox root, outside the repository, the literature pack, the sealed store and the home directory itself,
    and look like a run (only run zones and probe leftovers at its top level)."""
    from paperflow.read import task as RT
    if not run_arg:
        raise CLIError("clean needs --run", EXIT_USAGE)
    try:
        root = T.check_root(root_arg)          # refuses a root inside the repository, the pack or the sealed store
    except T.BuildError as e:
        raise CLIError(f"clean refused: {e}", EXIT_INTEGRITY)
    if not root.is_dir():
        raise CLIError(f"clean refused: the sandbox root {root} does not exist", EXIT_USAGE)
    given = Path(run_arg).expanduser()
    p = given if given.is_absolute() else root / given
    if T.inside(p, REPO) or T.inside(REPO, p):
        raise CLIError(f"clean refused: {p} is inside the repository (or holds it)", EXIT_INTEGRITY)
    if not p.exists() and not p.is_symlink():
        raise CLIError(f"clean: {p} does not exist", EXIT_USAGE)
    if p.is_symlink() or not p.is_dir():
        raise CLIError(f"clean refused: {p} is not a real directory", EXIT_INTEGRITY)
    rp, rr = p.resolve(), root.resolve()
    if rp.parent != rr:
        raise CLIError(f"clean refused: {p} is not a run directly under the sandbox root {root}", EXIT_INTEGRITY)
    for other, what in ((Path(RT.DEFAULT_PACK), "literature pack"), (T.sealed_root(), "sealed store"),
                        (Path.home(), "home directory")):
        if other is not None and (T.inside(other, rp) or (what != "home directory" and T.inside(rp, other))):
            raise CLIError(f"clean refused: {p} holds or lies in the {what}", EXIT_INTEGRITY)
    if not T._RUN_ID.match(rp.name):
        raise CLIError(f"clean refused: {rp.name!r} is not a run id", EXIT_INTEGRITY)
    names = [c.name for c in rp.iterdir()]
    zones = [n for n in names if n in T.ZONES]
    stray = [n for n in names if n not in T.ZONES and not n.startswith(_LEFTOVER_PREFIXES)]
    if not zones or stray:
        raise CLIError(f"clean refused: {p} does not look like a run directory (zones {zones}, other entries "
                       f"{stray[:5]})", EXIT_INTEGRITY)
    return rp


def make_writable(top: Path) -> int:
    """chmod u+rwx on every directory and u+rw on every file under `top` (frozen rounds are read-only); symbolic
    links are never followed or changed.  Returns the number of entries whose mode changed."""
    n = 0
    stack = [Path(top)]
    while stack:
        d = stack.pop()
        st = os.lstat(d)
        if stat.S_ISLNK(st.st_mode):
            continue
        want = st.st_mode | stat.S_IRWXU
        if want != st.st_mode:
            os.chmod(d, stat.S_IMODE(want))
            n += 1
        with os.scandir(d) as it:
            for e in it:
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(Path(e.path))
                    continue
                m = e.stat(follow_symlinks=False).st_mode
                want = m | stat.S_IRUSR | stat.S_IWUSR
                if want != m:
                    os.chmod(e.path, stat.S_IMODE(want))
                    n += 1
    return n


def remove_tree(top: Path) -> None:
    def retry(func, path, _exc):
        try:
            os.chmod(path, stat.S_IRWXU)
        except OSError:
            pass
        func(path)
    if sys.version_info >= (3, 12):
        shutil.rmtree(top, onexc=retry)
    else:
        shutil.rmtree(top, onerror=retry)


def cmd_clean(a) -> dict:
    p = clean_target(a.run, a.root)
    files = sum(1 for _ in p.rglob("*"))
    changed = make_writable(p)
    remove_tree(p)
    if p.exists():
        raise CLIError(f"clean: {p} could not be removed completely", EXIT_EVAL)
    return {"removed": str(p), "entries": files, "made_writable": changed}


# ============================================================================================ compare
def compare_main(paths) -> int:
    """`compare A B`: paperflow.repro.eval.compare.main([A, B]) (interface I6), imported only when used."""
    if len(paths) != 2:
        print(json.dumps({"error": "compare needs exactly two paths: compare A B"}, indent=1), flush=True)
        return EXIT_USAGE
    try:
        from .eval import compare as EC
    except ImportError as e:
        print(json.dumps({"error": f"paperflow.repro.eval.compare is not available: {e}"}, indent=1), flush=True)
        return EXIT_EVAL
    return int(EC.main([str(x) for x in paths]))


COMMANDS = {"build": cmd_build, "probe": cmd_probe, "session": cmd_session, "approve": cmd_approve,
            "freeze": cmd_freeze, "evaluate": cmd_evaluate, "select": cmd_select, "reveal": cmd_reveal,
            "transfer": cmd_transfer, "export": cmd_export, "report": cmd_report, "status": cmd_status,
            "clean": cmd_clean, "reaudit": cmd_reaudit, "compare": None}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m paperflow.repro", description=__doc__.split("\n")[0])
    p.add_argument("command", choices=sorted(COMMANDS))
    p.add_argument("paths", nargs="*", help="compare: the two verdicts (or evaluation dirs) A and B")
    p.add_argument("--run")
    p.add_argument("--root")
    p.add_argument("--json", action="store_true")
    p.add_argument("--bench-dir", action="append", default=[])
    # build
    p.add_argument("--paper")
    p.add_argument("--inputs", default="gold")
    p.add_argument("--figure-sheet")
    p.add_argument("--allow-dev-sheet", action="store_true")
    p.add_argument("--paper-dir")
    p.add_argument("--run-id")
    p.add_argument("--label")
    # probe / session
    p.add_argument("--backend", default="codex", choices=("codex", "opencode", "claude", "mock"))
    p.add_argument("--stage", choices=("card", "fills", "impl", "repair"))
    p.add_argument("--round", type=int)
    p.add_argument("--mock-script")
    p.add_argument("--model", default="auto")
    p.add_argument("--effort", default="low")
    p.add_argument("--timeout", type=float)
    p.add_argument("--allow-unconfined", action="store_true")
    # approve
    p.add_argument("--what", choices=("card", "ledger", "g4"))
    p.add_argument("--reviewer")
    p.add_argument("--date")
    p.add_argument("--decision")
    p.add_argument("--notes", help="approve --what card --decision reject: the reviewer's notes (UTF-8 text file)")
    p.add_argument("--accept-findings", action="store_true")
    # reaudit
    p.add_argument("--reason", help="reaudit: why the sessions are re-audited (recorded in each session record)")
    p.add_argument("--clear-outside", action="append", metavar="LABEL:PATH",
                   help="reaudit: an outside path of session LABEL's own audit that the re-audit may clear (checked "
                        "by the operator; repeat for each path)")
    # evaluate
    p.add_argument("--target", choices=("original", "ies134"))
    p.add_argument("--isolation", default="auto", choices=("auto", "bwrap", "sandbox-exec", "none"))
    p.add_argument("--trusted-only", action="store_true")
    p.add_argument("--python")
    p.add_argument("--force", action="store_true")
    p.add_argument("--again", action="store_true")
    p.add_argument("--require-same-build", action="store_true",
                   help="exit 4 when the parent's interpreter build differs from the evaluator child's")
    # export
    p.add_argument("--to")
    return p


def main(argv=None) -> int:
    try:
        a = parser().parse_args(argv)
    except SystemExit as e:
        return EXIT_USAGE if e.code not in (0, None) else EXIT_OK
    if a.command == "compare":
        return compare_main(a.paths)
    if a.paths:
        print(json.dumps({"error": f"unexpected arguments {a.paths} for {a.command}"}, indent=1))
        return EXIT_USAGE
    try:
        out = COMMANDS[a.command](a)
        code = EXIT_OK
    except CLIError as e:
        out, code = {"error": str(e)}, e.code
    except Exception as e:  # noqa: BLE001 - map the known refusals; anything else in the evaluator is exit 5
        out, code = {"error": f"{type(e).__name__}: {e}"}, _exit_of(e)
    print(json.dumps(out, indent=1, sort_keys=True, default=str))
    return code


def _exit_of(e: Exception) -> int:
    from .eval import evaluate as E
    from .eval import isolate as ISO
    from .runner import run as RUN
    if isinstance(e, (T.IntegrityError, E.IntegrityError)):
        return EXIT_INTEGRITY
    if isinstance(e, (ISO.IsolationUnavailable, ISO.UntrustedRefused, RUN.EnvironmentBlocked)):
        return EXIT_ENV
    if isinstance(e, T.BuildError):
        return EXIT_INTEGRITY
    if isinstance(e, (FileNotFoundError, KeyError, ValueError)):
        return EXIT_USAGE if "usage" in str(e).lower() else EXIT_EVAL
    return EXIT_EVAL


__all__ = ["main", "parser", "COMMANDS", "CLIError", "EXIT_OK", "EXIT_USAGE", "EXIT_INTEGRITY", "EXIT_ENV",
           "EXIT_EVAL", "stage_original_jobs", "protocol_record", "eval_inputs", "gold_params", "sealed_of",
           "build_check", "clean_target", "make_writable", "compare_main", "chained_inputs", "require_seeds",
           "selection_problems", "metamorphic_plan", "child_hide", "seed_secrets", "feedback_secrets",
           "write_rejudge_dir", "reject_card"]
