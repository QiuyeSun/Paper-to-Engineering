"""python -m paperflow.read {build,run,validate,score,audit,probe}

    build     make a fresh sandbox for one paper (prints the run directory)
    run       build + one or more agent sessions (Codex gpt-6.1-sol low by default, `--model auto`, resolved once per
              batch), each followed by validation, rollout audit and, with --reference, scoring; prints a summary
              per session
    validate  validate an extraction against a paper's MinerU text
    score     score an extraction against a curated reference (adapter name, benchmark id or JSON); exit 3 when
              the gate fails
    audit     audit a Codex rollout file for paths outside the sandbox and benchmark markers
    probe     build a sandbox and run only the `codex sandbox` confinement probe
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent.parent
if str(REPO_DIR) not in sys.path:                       # providers/ lives at the repository root
    sys.path.insert(0, str(REPO_DIR))


def _paper_args(p):
    p.add_argument("--short-id", default=None, help="literature pack short_id (e.g. liu2016_barry)")
    p.add_argument("--mineru-dir", default=None, help="a MinerU output folder (full.md, content_list.json)")
    p.add_argument("--mineru-zip", default=None, help="a MinerU cache zip (Zotero plug-in format)")
    p.add_argument("--root", default=None, help="sandbox root (default ~/.cache/ai4r/paperflow/runs)")
    p.add_argument("--label", default="")


def _build(a, label_suffix=""):
    from . import task
    return task.build_task(a.short_id, mineru_dir=a.mineru_dir, mineru_zip=a.mineru_zip, root=a.root,
                           label="_".join(x for x in (a.label, label_suffix) if x))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m paperflow.read", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build", help="make a sandbox")
    _paper_args(p)
    p = sub.add_parser("run", help="build + agent session(s) + validate (+ score)")
    _paper_args(p)
    p.add_argument("--backend", default="codex")
    p.add_argument("--provider", default="openai")
    p.add_argument("--model", default="auto", help="model id, or auto (Codex: first registry candidate that answers)")
    p.add_argument("--effort", default="low")
    p.add_argument("--timeout", type=float, default=1800.0)
    p.add_argument("--repeat", type=int, default=1, help="independent sessions, each in its own fresh sandbox")
    p.add_argument("--reference", default=None, help="score against this reference (e.g. barry_liu2016)")
    p.add_argument("--no-probe", action="store_true", help="skip the codex sandbox probe")
    p.add_argument("--summary-json", default=None)
    p = sub.add_parser("validate", help="validate an extraction")
    p.add_argument("extraction")
    p.add_argument("--paper-dir", required=True)
    p.add_argument("--json", default=None)
    p = sub.add_parser("score", help="score an extraction")
    p.add_argument("extraction")
    p.add_argument("--reference", required=True)
    p.add_argument("--rtol", type=float, default=1e-4)
    p.add_argument("--json", default=None)
    p = sub.add_parser("audit", help="audit a Codex rollout")
    p.add_argument("rollout")
    p.add_argument("--workdir", required=True)
    p.add_argument("--json", default=None)
    p = sub.add_parser("probe", help="sandbox probe only")
    _paper_args(p)
    a = ap.parse_args(argv)

    if a.cmd == "build":
        rec = _build(a)
        print(rec["run_dir"])
        print(json.dumps({k: rec[k] for k in ("paper_files", "leak_check")}, indent=1))
        return 0
    if a.cmd == "validate":
        from . import validate
        return validate.main([a.extraction, "--paper-dir", a.paper_dir] + (["--json", a.json] if a.json else []))
    if a.cmd == "score":
        from . import score
        return score.main([a.extraction, "--reference", a.reference, "--rtol", str(a.rtol)]
                          + (["--json", a.json] if a.json else []))
    if a.cmd == "audit":
        from . import audit, task
        from . import run as run_mod
        rep = audit.audit_rollout(Path(a.rollout), Path(a.workdir), task.benchmark_markers(), run_mod.forbidden_strings())
        print(json.dumps({k: v for k, v in rep.items() if k != "calls"}, indent=1, ensure_ascii=False))
        if a.json:
            Path(a.json).write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
        return 0 if rep["ok"] else 1
    if a.cmd == "probe":
        from providers.adapters import AgentTask, get_backend
        from . import audit, run
        rec = _build(a, "probe")
        be = get_backend("codex")
        t = AgentTask(prompt="", workdir=Path(rec["work"]), log_dir=Path(rec["logs"]), model="probe",
                      network=False, extra=run.codex_extra(rec))
        pr = audit.sandbox_probe(be, t, run.probe_checks(rec))
        (Path(rec["logs"]) / ".probe_canary").unlink(missing_ok=True)
        print(json.dumps(pr, indent=1))
        return 0 if pr.get("ok") else 1
    # run
    from . import run, score
    from . import references
    ref = references.load(a.reference) if a.reference else None
    summary = []
    rc = 0
    resolved = None
    if a.backend != "mock":                           # once per batch: `auto` probes the candidates only here
        try:
            resolved = run.resolve_model(a.backend, a.model, a.effort, a.provider)
        except RuntimeError as e:
            print(f"model resolution FAILED: {e}")
            return 1
        print(f"model {resolved['model']} (requested {a.model}, resolved once for {a.repeat} session(s))", flush=True)
    for i in range(a.repeat):
        rec = _build(a, f"r{i + 1}" if a.repeat > 1 else "")
        print(f"[{i + 1}/{a.repeat}] sandbox {rec['run_dir']}", flush=True)
        try:
            rr = run.run_extraction(rec, a.backend, a.model, a.effort, a.provider, a.timeout, probe=not a.no_probe,
                                    resolved=resolved, reference=ref)
        except RuntimeError as e:
            print(f"  FAILED: {e}")
            summary.append({"run_id": rec["run_id"], "run_dir": rec["run_dir"], "error": str(e)})
            rc = 1
            continue
        row = {"run_id": rec["run_id"], "run_dir": rec["run_dir"], "status": rr["status"], "model": rr["model"],
               "effort": a.effort, "wall_s": rr["wall_s"], "usage": rr.get("usage"),
               "attempts": len((rr.get("agent") or {}).get("attempts") or []) or 1,
               "validation": rr.get("validation"), "audit_ok": (rr.get("audit") or {}).get("ok"),
               "probe_ok": (rr.get("sandbox_probe") or {}).get("ok"),
               "task_text_sha256": rr.get("task_text_sha256"), "validator_sha256": rr.get("validator_sha256"),
               "scorer_sha256": rr.get("scorer_sha256"), "code_frozen": rr.get("code_frozen"),
               "reference": rr.get("reference")}
        if ref and (Path(rec["result"]) / "paper_params.json").is_file():
            doc = json.loads((Path(rec["result"]) / "paper_params.json").read_text(encoding="utf-8"))
            sc = score.score(doc, ref)
            (Path(rec["result"]) / "score.json").write_text(json.dumps(sc, indent=1, ensure_ascii=False),
                                                           encoding="utf-8")
            row["score"] = {k: sc["totals"][k] for k in ("precision", "recall", "value_accuracy", "tp", "wrong",
                                                         "spurious", "fn", "figure_tp", "figure_total", "flagged",
                                                         "not_in_paper", "fabricated", "recall_all_reference")}
            row["score"]["reported_results"] = {k: sc["reported_results"][k] for k in
                                                ("found", "reference_text_results", "figure_found")}
            row["score"]["gate"] = sc["gate"]
            row["score"]["reference_sha256"] = sc.get("reference_sha256")
            row["score"]["strata"] = {k: {x: v[x] for x in ("tp", "wrong", "spurious", "fn", "figure_tp",
                                                         "figure_wrong", "precision", "recall")}
                                      for k, v in sc["strata"].items()}
            score.print_summary(sc)
        v = row.get("validation") or {}
        print(f"  status {row['status']} model {row['model']} wall {row['wall_s']} s usage {row['usage']}")
        print(f"  validation ok={v.get('ok')} errors={v.get('n_errors')} warnings={v.get('n_warnings')} "
              f"audit ok={row['audit_ok']} probe ok={row['probe_ok']}", flush=True)
        summary.append(row)
    if a.summary_json:
        Path(a.summary_json).write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return rc
