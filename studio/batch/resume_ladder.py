"""Continue the tier ladder of papers whose verdict an audit lowered after the ladder had already stopped.

A paper stops climbing A -> B -> C as soon as a round scores "reproduced".  When a later audit excludes unfair
targets or tightens tolerances (apply_audit.py), that round can drop to partial/failed, but the paper stays "done"
and never gets the B/C rounds it would have had.  This puts such papers back to the code stage: the orchestrator
reuses every round already scored (score.json, as re-scored by the audit) and runs only the rounds still missing,
then IES134 again.  The rule is applied to every paper alike, whatever its result or authors.

    python3 resume_ladder.py BATCH_ROOT [KEY ...] [--apply]     (no KEY = scan all papers)
Safe while a --watch orchestrator runs (it picks the papers up); nothing is deleted.
"""
import datetime
import json
import sys
from pathlib import Path

args = [a for a in sys.argv[1:] if a != "--apply"]
apply = "--apply" in sys.argv
root = Path(args[0]).expanduser()
keys = args[1:] or sorted(p.name for p in (root / "papers").iterdir() if (p / "status.json").is_file())
MAXR = {"A": 2, "B": 2, "C": 1}
n = 0
for k in keys:
    stp = root / "papers" / k / "status.json"
    if not stp.is_file():
        continue
    st = json.loads(stp.read_text())
    best = st.get("best") or {}
    hist = st.get("history") or []
    if st.get("stage") != "done" or st.get("state") not in ("failed", "partial") or best.get("verdict") == "reproduced":
        continue
    # the ladder stopped on a round that scored "reproduced" when it ran (the event log keeps the original verdict;
    # history / best were re-scored by the audit)
    stopped_early = any("→ reproduced" in (e.get("text") or "") and "结束" in (e.get("text") or "") for e in st.get("events") or [])
    tried = {h.get("tier") for h in hist}
    remaining = [t for t in ("A", "B", "C") if t not in tried or sum(1 for h in hist if h.get("tier") == t) < MAXR[t]]
    if not stopped_early or not remaining or "C" in tried and sum(1 for h in hist if h.get("tier") == "C") >= MAXR["C"]:
        continue
    n += 1
    print(f"{k}: {st.get('state')} (best {best.get('tag')} {best.get('n_ok')}/{best.get('n')}), rounds {[h.get('tag') for h in hist]} -> continue with {remaining}")
    if not apply:
        continue
    t = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    ev = st.get("events") or []
    ev.append({"t": t, "text": "审计重评分后复现结论下调，按统一规则继续未完成的复现层级"})
    st.update(stage="prep", state="prepared", repro_done=False, ies_done=False, updated=t, events=ev[-200:],
              resumed_after_audit=t)
    stp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
print(n, "paper(s)", "resumed" if apply else "would be resumed (dry run)")
