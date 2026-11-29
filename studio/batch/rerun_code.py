"""Run the coding tiers of a finished paper again on its (corrected) sealed prep, keeping the previous run.

Used after an approved prep correction (data a coder never received, a unit label copied wrong from a table header,
an over-redacted input paragraph, a missing solver package): unlike requeue.py, prep is NOT redone, so the corrected
targets.json / brief.md / paper_blind.md / supplied files stay as reviewed.  Previous rounds and IES134 results move to
runs_prev/<n>/ and the old status goes to status["previous_runs"]; the new result replaces the old one whatever it is.

    python3 rerun_code.py BATCH_ROOT SEALED_ROOT KEY [KEY ...] --reason TEXT [--apply]
Safe while a --watch orchestrator runs (it picks the papers up); a paper that is running is skipped.
"""
import datetime
import json
import shutil
import sys
from pathlib import Path

args = [a for a in sys.argv[1:] if a != "--apply"]
apply = "--apply" in sys.argv
reason = "按审核通过的修正重跑编码层级"
if "--reason" in args:
    i = args.index("--reason")
    reason = args[i + 1]
    del args[i:i + 2]
root, sealed, keys = Path(args[0]).expanduser(), Path(args[1]).expanduser(), args[2:]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import orchestrator as O  # noqa: E402  (build_work: the coder workspace from the corrected sealed prep)
for k in keys:
    d = root / "papers" / k
    stp = d / "status.json"
    if not stp.is_file():
        print(k, "no status.json")
        continue
    st = json.loads(stp.read_text())
    if st.get("state") == "running" or st.get("stage") not in ("done", None):
        print(k, f"stage {st.get('stage')} / {st.get('state')}: skipped")
        continue
    if not st.get("prep_done"):
        print(k, "prep not done: use requeue.py")
        continue
    prev = st.get("previous_runs", [])
    n = len(prev) + 1
    print(k, f"{st.get('state')} -> coding tiers again on the kept prep (previous run kept as runs_prev/{n})")
    if not apply:
        continue
    keep = d / "runs_prev" / str(n)
    keep.mkdir(parents=True, exist_ok=True)
    for sub in ("rounds", "ies134", "work", "summary.json"):
        if (d / sub).exists():
            shutil.move(str(d / sub), str(keep / sub))
    t = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    old = {x: v for x, v in st.items() if x not in ("events", "previous_runs")}
    ev = st.get("events", [])
    ev.append({"t": t, "text": f"{reason}：上一轮结果为「{old.get('state')}」，已存档"})
    keepf = ("prep_done", "prep_run", "n_targets", "feasibility", "category", "supplied_withheld", "meta")
    new = {x: st[x] for x in keepf if x in st}
    new.update(stage="prep", state="prepared", updated=t, events=ev[-200:], previous_runs=prev + [old],
               history=[], best=None, repro_done=False, ies_done=False)
    stp.write_text(json.dumps(new, ensure_ascii=False, indent=1))
    O.build_work(O.Paper(root, sealed, k))  # rebuilt from the corrected prep (re-checks blind-copy leaks)
    print(k, "workspace rebuilt; queued for the coding tiers")
