"""Run a finished paper again from prep (e.g. after supplementary data were added to src/supplied/).
The previous run is kept: rounds/ -> runs_prev/<n>/rounds, ies134/ -> runs_prev/<n>/ies134, sealed prep ->
SEALED/<key>/prep_prev<n>, and the old status (minus events) is appended to status["previous_runs"].
Run with the orchestrator stopped:  python3 requeue.py BATCH_ROOT SEALED_ROOT KEY [KEY ...] [--reason TEXT] [--force] [--apply]"""
import datetime, json, shutil, sys
from pathlib import Path

args = [a for a in sys.argv[1:]]
apply = "--apply" in args; force = "--force" in args
args = [a for a in args if a not in ("--apply", "--force")]
reason = "补充数据后重跑"
if "--reason" in args:
    i = args.index("--reason"); reason = args[i + 1]; del args[i:i + 2]
root, sealed, keys = Path(args[0]).expanduser(), Path(args[1]).expanduser(), args[2:]
KEEP = ("events", "previous_runs")
for k in keys:
    d = root / "papers" / k; stp = d / "status.json"
    if not stp.exists():
        print(k, "no status.json"); continue
    st = json.loads(stp.read_text())
    if st.get("state") == "running" and not force:  # --force: a run interrupted by stopping the orchestrator
        print(k, "is running; skipped (use --force only with the orchestrator stopped)"); continue
    prev = st.get("previous_runs", [])
    n = len(prev) + 1
    old = {x: v for x, v in st.items() if x not in KEEP}
    print(k, f"{st.get('state')} -> queued (run {n + 1}; previous kept as runs_prev/{n})")
    if not apply:
        continue
    keep = d / "runs_prev" / str(n); keep.mkdir(parents=True, exist_ok=True)
    for sub in ("rounds", "ies134", "work", "summary.json"):
        if (d / sub).exists():
            shutil.move(str(d / sub), str(keep / sub))
    if (sealed / k / "prep").exists():
        shutil.move(str(sealed / k / "prep"), str(sealed / k / f"prep_prev{n}"))
    ev = st.get("events", [])
    ev.append({"t": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
               "text": f"{reason}：上一轮结果为「{old.get('state')}」，已存档，重新读论文"})
    new = {"stage": "queued", "state": "queued", "updated": ev[-1]["t"], "events": ev[-200:],
           "previous_runs": prev + [old]}
    stp.write_text(json.dumps(new, ensure_ascii=False, indent=1))
