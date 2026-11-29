"""Re-run IES134 comparisons against the class-specific baseline (meeting 2026-11-19, task 2).  Runs on the compute host.

    python studio/batch/ies134_baseline_rerun.py --root ~/ai4r-batch --plan ~/ai4r-batch/baselines/rerun_plan.json [--workers 6]

rerun_plan.json: {"<paper key>": {"bid": "gas_net.dynamic", "class_zh": "...", "baseline_zh": "...", "scenarios": ["D1_gas_step"]}}

Per paper (ROOT/papers/<key>/ies134/, which must hold a previous ies134_results.json):
  * the NR-based deliverables (ies134_results.json, REPORT_IES134.md, ADAPTATION.md, figures/, code/) are kept in
    ies134/previous/ (first run only) and offered to the agent as `previous/`;
  * ies134/kit is replaced by the current ROOT/kit/ies134 (with scenarios/ and baselines/);
  * Codex runs prompts/ies134_baseline.md (log: rounds/ies134_baseline_<n>/); one retry when the result lacks the
    class_baseline field or a planned scenario;
  * ies134/baseline_run.json records the run; summary.json is rebuilt (orchestrator.build_summary).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import orchestrator as O  # noqa: E402


def rmtree_rw(p: Path):
    """rmtree that also removes read-only files (the IES134 kit is copied read-only)."""
    import os
    import stat

    def onerr(func, path, _exc):
        os.chmod(os.path.dirname(path), stat.S_IRWXU)
        os.chmod(path, stat.S_IRWXU)
        func(path)
    shutil.rmtree(p, onerror=onerr)

KEEP = ("ies134_results.json", "REPORT_IES134.md", "ADAPTATION.md")
KEEP_DIRS = ("figures", "code", "cases", "artifacts")


def missing(res: dict, plan: dict):
    if not isinstance(res, dict) or not res.get("class_baseline"):
        return ["class_baseline"]
    sc = res.get("scenarios") or {}
    return [s for s in plan["scenarios"] if s not in sc and f"adapted_{s}" not in sc]


def rerun(root: Path, sealed: Path, key: str, plan: dict, effort: str, timeout_s: int) -> dict:
    ies = root / "papers" / key / "ies134"
    rounds = root / "papers" / key / "rounds"
    rec = {"key": key, "bid": plan["bid"], "started": O.now()}
    if not (ies / "ies134_results.json").exists() and not (ies / "previous" / "ies134_results.json").exists():
        rec.update(state="skipped", reason="no previous ies134_results.json")
        return rec
    import os
    prev = ies / "previous"
    if not prev.exists():  # atomic: previous/ appears only after a complete copy
        tmp = ies / "previous.partial"
        if tmp.exists():
            rmtree_rw(tmp)
        tmp.mkdir()
        for f in KEEP:
            if (ies / f).exists():
                shutil.copy2(ies / f, tmp / f)
        for d in KEEP_DIRS:
            if (ies / d).is_dir():
                shutil.copytree(ies / d, tmp / d, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        os.replace(tmp, prev)
    if not (prev / "ies134_results.json").exists():
        rec.update(state="skipped", reason="backup of the previous result is missing")
        return rec
    for f in KEEP:
        (ies / f).unlink(missing_ok=True)
    if (ies / "figures").is_dir():
        shutil.rmtree(ies / "figures")
    if (ies / "kit").exists():
        rmtree_rw(ies / "kit")
    shutil.copytree(root / "kit" / "ies134", ies / "kit", ignore=shutil.ignore_patterns("__pycache__", "cache"))
    # cached references of the baselines are large but identical for every paper: link instead of copying
    import stat
    for b in (root / "kit" / "ies134" / "baselines").glob("*/cache"):
        dst = ies / "kit" / "baselines" / b.parent.name / "cache"
        dst.mkdir(parents=True, exist_ok=True)
        for f in b.iterdir():  # per-file read-only links: new entries stay local, shared ones cannot be overwritten
            if f.is_file() and not (dst / f.name).exists():
                os.chmod(f, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
                (dst / f.name).symlink_to(f)
    shutil.copy2(root / "docs" / "design" / "IES134_baseline_scenarios.md", ies / "SCENARIOS.md")
    tmpl = (HERE / "prompts" / "ies134_baseline.md").read_text()
    for n in (1, 2):
        prompt = O.fill(tmpl, PYTHON=O.PYTHON, CLASS_ZH=plan["class_zh"], BASELINE_ZH=plan["baseline_zh"], BID=plan["bid"],
                        SCENARIOS=", ".join(plan["scenarios"]) + (" — these are the steady suite conditions: load each with ies134kit.load_condition(key), "
                                                                     "the NR reference with ies134kit.load_reference(key)" if "base" in plan["scenarios"] else ""),
                        MINUTES=timeout_s // 60 - 5)
        if n > 1:
            prompt += f"\nNOTE: a previous attempt in this folder left ies134_results.json incomplete ({rec.get('missing')}). Finish the deliverables.\n"
        r = O.codex_run(ies, prompt, rounds / f"ies134_baseline_{n}", effort, timeout_s)
        res = O.jload(ies / "ies134_results.json", {}) or {}
        miss = missing(res, plan)
        rec.update(tries=n, run=r, missing=miss, verdict=res.get("verdict"))
        if not miss:
            break
    rec.update(state="done" if not rec["missing"] else "incomplete", finished=O.now())
    if rec["state"] != "done" and (not (ies / "ies134_results.json").exists() or "class_baseline" in rec.get("missing", [])):
        # keep the page showing the complete previous result rather than nothing or a half-written new one
        failed = ies / f"failed_{time.strftime('%H%M%S')}"
        failed.mkdir()
        for f in KEEP:
            if (ies / f).exists():
                shutil.move(str(ies / f), failed / f)
            if (prev / f).exists():
                shutil.copy2(prev / f, ies / f)
        if (ies / "figures").is_dir():
            shutil.move(str(ies / "figures"), failed / "figures")
        if (prev / "figures").is_dir():
            shutil.copytree(prev / "figures", ies / "figures")
        rec["restored_previous"] = True
    try:
        pp = O.Paper(root, sealed, key)
        cur = O.jload(ies / "ies134_results.json", {}) or {}
        if cur.get("verdict") or cur.get("applicable"):  # keep status.json in step with the result file the page shows
            pp.update(ies_verdict=cur.get("verdict"), ies_applicable=cur.get("applicable"))
        O.build_summary(pp)
    except Exception as e:  # noqa: BLE001
        rec["summary_error"] = repr(e)
    (ies / "baseline_run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=str))
    O.log(f"{key}: baseline rerun ({plan['bid']}) {rec['state']} verdict {rec.get('verdict')}")
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--keys", default="", help="optional subset")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--effort", default=O.EFFORT_CODE)
    ap.add_argument("--timeout-min", type=int, default=O.ROUND_TIMEOUT_S // 60)
    ap.add_argument("--sealed", default=str(O.HOME / "ai4r-batch-sealed"))
    a = ap.parse_args()
    root, sealed = Path(a.root).expanduser(), Path(a.sealed).expanduser()
    plan = json.loads(Path(a.plan).expanduser().read_text())
    keys = [k for k in plan if (root / "papers" / k).is_dir() and (not a.keys or k in a.keys.split(","))]
    for bid in sorted({plan[k]["bid"] for k in keys}):
        if not (root / "kit" / "ies134" / "baselines" / bid / "baseline.py").is_file():
            raise SystemExit(f"baseline {bid} is not built yet (kit/ies134/baselines/{bid}/baseline.py)")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        recs = list(ex.map(lambda k: rerun(root, sealed, k, plan[k], a.effort, a.timeout_min * 60), keys))
    out = root / f"baseline_rerun_{time.strftime('%Y%m%d_%H%M')}.json"
    out.write_text(json.dumps(recs, ensure_ascii=False, indent=1, default=str))
    O.log(f"baseline rerun finished in {time.time() - t0:.0f} s -> {out}")


if __name__ == "__main__":
    main()
