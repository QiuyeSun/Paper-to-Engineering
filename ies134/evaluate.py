"""evaluate: clean-room residuals of a run's workspace with the existing evaluator package.

Calls ies134eval.run_eval.main(["--ws", ..., "--labels", ..., "--out", ...]) in-process
(evaluator/ies134eval/run_eval.py; its CLI is the API).  Nothing is re-implemented here.
"""
from __future__ import annotations

import contextlib
import csv
import importlib
import io
import json
import os
import sys
import time
import traceback
from pathlib import Path

from .config import REPO_DIR
from .envinfo import THREAD_VARS
from . import textio
from .legacy import now, write_json

HEADLINE_CHECKS = ("E1", "E2", "G1", "H1", "H2", "H3", "H6", "C1", "C3", "C6")


def import_sibling(module: str, subdir: str):
    """Import a sibling package of the repo (evaluator/, postprocess/) without installing it."""
    try:
        return importlib.import_module(module)
    except ImportError:
        p = REPO_DIR / subdir
        if p.is_dir() and str(p) not in sys.path:
            sys.path.insert(0, str(p))
        return importlib.import_module(module)


def load_run(run_dir: Path) -> dict:
    f = Path(run_dir) / "run.json"
    if not f.exists():
        raise SystemExit(f"{f} not found (run `python -m ies134 run-legacy` first)")
    return json.loads(f.read_text(encoding="utf-8"))


def headline(rows: list) -> list:
    out = []
    for r in rows:
        cid = r["check"].split(" ", 1)[0]
        if cid in HEADLINE_CHECKS:
            out.append({"network": r["network"], "check": r["check"], "unit": r["unit"], "max_abs": float(r["max_abs"])})
    cpl = [float(r["max_abs"]) for r in rows if r["network"] == "coupling" and r["max_abs"] not in ("", "nan")]
    if cpl:
        out.append({"network": "coupling", "check": "max over coupling identities", "unit": "MW or m3/h",
                    "max_abs": max(cpl)})
    return out


def evaluate(run_dir, no_pandapower: bool = False, tight_ws=None) -> int:
    run_dir = Path(run_dir).resolve()
    rec = load_run(run_dir)
    ws = run_dir / rec["outputs"]["workspace"]
    if not ws.exists():
        print(f"no workspace {ws}; run-legacy status was {rec.get('status')}")
        return 2
    out = run_dir / "eval"
    out.mkdir(exist_ok=True)
    step = {"started": now(), "out": "eval"}
    try:
        run_eval = import_sibling("ies134eval.run_eval", "evaluator")
        import ies134eval
        step["evaluator_version"] = ies134eval.__version__
        step["evaluator_path"] = str(Path(ies134eval.__file__).parent)
    except Exception as e:  # noqa: BLE001
        print(f"evaluator package not importable: {e!r}")
        rec.setdefault("steps", {})["evaluate"] = step | {"status": "failed", "error": repr(e)}
        write_json(run_dir / "run.json", rec)
        return 2
    if not no_pandapower:
        try:
            importlib.import_module("pandapower")
        except Exception:  # noqa: BLE001
            no_pandapower = True
            step["note"] = "pandapower not importable; cross-solve E5 skipped"
    argv = ["--ws", str(ws), "--labels", str(run_dir / "scratch_demo"), "--out", str(out)]
    if tight_ws:
        argv += ["--tight-ws", str(tight_ws)]
    if no_pandapower:
        argv.append("--no-pandapower")
    step["argv"] = ["python", "-m", "ies134eval.run_eval", *argv]
    step["blas_threads_env"] = {v: os.environ.get(v) for v in THREAD_VARS}
    t0 = time.monotonic()
    buf = io.StringIO()
    status = "ok"
    try:
        with contextlib.redirect_stdout(buf):
            run_eval.main(argv)
    except Exception:  # noqa: BLE001
        status = "failed"
        textio.write_text(out / "evaluate_error.txt", traceback.format_exc())
    textio.write_text(out / "evaluate.log", buf.getvalue())
    step["wall_s"] = round(time.monotonic() - t0, 3)
    summ = out / "residual_summary.csv"
    if status == "ok" and summ.exists():
        rows = list(csv.DictReader(summ.open(newline="", encoding="utf-8")))
        step["n_checks"] = len(rows)
        step["headline"] = headline(rows)
    step.update({"status": status, "finished": now()})
    rec.setdefault("steps", {})["evaluate"] = step
    write_json(run_dir / "run.json", rec)
    print(buf.getvalue().strip())
    print(f"evaluate: {status} ({step['wall_s']} s) -> {out}")
    for h in step.get("headline", []):
        print(f"  {h['network']:9s} {h['max_abs']:.3e} {h['unit']:10s} {h['check'][:70]}")
    return 0 if status == "ok" else 1
