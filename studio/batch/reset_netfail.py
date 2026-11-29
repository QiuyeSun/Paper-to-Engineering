"""Undo the effect of a model-service (network/proxy) outage on a batch root: rounds that ran with zero tokens
in under 3 minutes are dropped from history (so they run again), and preps that failed without doing any work
are queued again.  Run with the orchestrator stopped:  python3 reset_netfail.py BATCH_ROOT [--apply]"""
import json, shutil, sys
from pathlib import Path

root = Path(sys.argv[1]).expanduser(); apply = "--apply" in sys.argv
for stp in sorted((root / "papers").glob("*/status.json")):
    d = json.loads(stp.read_text()); k = stp.parent.name; ch = []
    if d.get("state") == "prep_failed" and not (d.get("prep_run") or {}).get("tokens"):
        d.update(stage="queued", state="queued", prep_done=False); ch.append("prep")
        if apply:
            shutil.rmtree(stp.parent / "rounds" / "prep", ignore_errors=True)
    h = d.get("history", [])
    bad = [x["tag"] for x in h if not x.get("tokens") and (x.get("wall_s") or 0) < 180]
    if bad:
        d["history"] = [x for x in h if x["tag"] not in bad]
        if d.get("best") and d["best"].get("tag") in bad:
            d["best"] = None
        d.update(repro_done=False, stage="prepared", state="prepared")
        for key in ("ies_verdict", "ies_done", "ies_state", "ies_applicable", "ies_run", "ies_runs", "ies_gate", "ies_ok", "ies_gate_attempts"):
            d.pop(key, None)
        ch.append("rounds " + ",".join(bad))
    elif d.get("ies_state") == "failed" and not (d.get("ies_run") or {}).get("tokens"):
        for key in ("ies_verdict", "ies_done", "ies_state", "ies_applicable", "ies_run", "ies_runs", "ies_gate", "ies_ok", "ies_gate_attempts"):
            d.pop(key, None)
        d.update(stage="prepared", state="prepared"); ch.append("ies134")
        if apply:
            for t in bad:
                shutil.rmtree(stp.parent / "rounds" / t, ignore_errors=True)
    if ch:
        d.setdefault("events", []).append({"t": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
                                           "text": "模型服务网络中断导致的空轮次已撤销，将重新运行"})
        print(k, "; ".join(ch))
        if apply:
            stp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
