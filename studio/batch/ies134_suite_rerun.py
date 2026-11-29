"""Rerun finished IES134 comparisons on the standard condition suite (docs/design/IES134_condition_suite.md).

Runs on the compute host next to the batch (it reuses orchestrator.codex_run):

    python studio/batch/ies134_suite_rerun.py --root ~/ai4r-batch --keys K1,K2,... [--workers 8]

Per paper (ROOT/papers/<key>/ies134/, which must hold a previous ies134_results.json):
  * keeps the previous deliverables as *_pre_suite.* and the old kit as kit_pre_suite/ (only on the first rerun);
  * copies the current ROOT/kit/ies134 (with conditions/) into ies134/kit;
  * runs Codex with prompts/ies134_suite.md (log: rounds/ies134_suite_<n>/);
  * checks that ies134_results.json now carries the suite and all ten condition keys; one retry otherwise;
  * writes ies134/suite_run.json (state, missing keys, Codex run record) and rebuilds summary.json
    (orchestrator.build_summary, as apply_audit.py / rescore.py do): the website shows the summary's copy of
    ies134_results.json for finished papers.  status.json is left alone.

    --summary-only   only rebuild summary.json of the given papers (after a rerun that ran without it)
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

SUITE = "ies134-suite-v1 (2026-11-17)"
KEYS = ["base", "load_0.5", "load_0.8", "load_1.2", "load_1.5", "load_2.0", "init_far", "ill_init", "ill_topo", "ill_weak"]
KEEP = ("ies134_results.json", "REPORT_IES134.md", "ADAPTATION.md")


def missing_keys(res: dict) -> list:
    cases = (res or {}).get("cases") or {}
    return [k for k in KEYS if k not in cases and f"adapted_{k}" not in cases]


def refresh_summary(root: Path, sealed: Path, key: str):
    O.build_summary(O.Paper(root, sealed, key))


def rerun(root: Path, sealed: Path, key: str, kit: Path, effort: str, timeout_s: int) -> dict:
    ies = root / "papers" / key / "ies134"
    rounds = root / "papers" / key / "rounds"
    rec = {"key": key, "suite": SUITE, "started": O.now()}
    if not (ies / "ies134_results.json").exists():
        rec.update(state="skipped", reason="no previous ies134_results.json")
        return rec
    for f in KEEP:
        src, dst = ies / f, ies / f.replace(".", "_pre_suite.", 1)
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
    if (ies / "figures").is_dir() and not (ies / "figures_pre_suite").exists():
        shutil.copytree(ies / "figures", ies / "figures_pre_suite")
    if (ies / "kit").exists():
        if not (ies / "kit_pre_suite").exists():
            (ies / "kit").rename(ies / "kit_pre_suite")
        else:
            shutil.rmtree(ies / "kit")
    shutil.copytree(kit, ies / "kit", ignore=shutil.ignore_patterns("__pycache__"))
    user = ""
    up = root / "papers" / key / "src" / "user_prompt.txt"
    if up.exists() and up.read_text().strip():
        user = "\nUser request for this paper (from the web interface):\n> " + up.read_text().strip().replace("\n", "\n> ") + "\n"
    tmpl = (HERE / "prompts" / "ies134_suite.md").read_text()
    for n in (1, 2):
        prompt = O.fill(tmpl, PYTHON=O.PYTHON, USER_REQUEST=user, MINUTES=timeout_s // 60 - 5)
        if n > 1:
            prompt += ("\nNOTE: a previous attempt in this folder left ies134_results.json without the suite keys "
                       f"{rec.get('missing')}. Finish the deliverables.\n")
        r = O.codex_run(ies, prompt, rounds / f"ies134_suite_{n}", effort, timeout_s)
        res = O.jload(ies / "ies134_results.json", {}) or {}
        miss = missing_keys(res)
        rec.update(tries=n, run=r, missing=miss, suite_field=res.get("suite"), verdict=res.get("verdict"))
        if not miss:
            break
    rec.update(state="done" if not rec["missing"] else "incomplete", finished=O.now())
    try:
        refresh_summary(root, sealed, key)
    except Exception as e:  # the deliverables are in place; the summary can be rebuilt with --summary-only
        rec["summary_error"] = repr(e)
    (ies / "suite_run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=str))
    O.log(f"{key}: suite rerun {rec['state']} (missing {rec['missing']}, verdict {rec.get('verdict')})")
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--keys", required=True, help="comma separated paper keys")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--effort", default=O.EFFORT_CODE)
    ap.add_argument("--timeout-min", type=int, default=O.ROUND_TIMEOUT_S // 60)
    ap.add_argument("--sealed", default=str(O.HOME / "ai4r-batch-sealed"))
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()
    root, sealed = Path(a.root).expanduser(), Path(a.sealed).expanduser()
    keys = [k.strip() for k in a.keys.split(",") if k.strip()]
    if a.summary_only:
        for k in keys:
            refresh_summary(root, sealed, k)
            O.log(f"{k}: summary.json rebuilt")
        return
    kit = root / "kit" / "ies134"
    if not (kit / "conditions" / "suite.json").exists():
        raise SystemExit(f"{kit} has no conditions/suite.json: rebuild the kit (build_kit.py) first")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        recs = list(ex.map(lambda k: rerun(root, sealed, k, kit, a.effort, a.timeout_min * 60), keys))
    out = root / f"suite_rerun_{time.strftime('%Y%m%d_%H%M')}.json"
    out.write_text(json.dumps(recs, ensure_ascii=False, indent=1, default=str))
    O.log(f"suite rerun finished in {time.time() - t0:.0f} s: " + ", ".join(f"{r['key']}={r['state']}" for r in recs) + f" -> {out}")


if __name__ == "__main__":
    main()
