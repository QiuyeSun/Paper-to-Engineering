"""Apply an independent prep audit: mark unfair targets `audit_excluded` in the sealed targets.json (first original
kept as targets_preaudit.json), so the scorer shows them but does not count them, and tier B never shows them.
status.n_targets becomes the number of counted targets, so a paper that has not started coding and keeps fewer than
3 is deferred by the orchestrator as usual.  Rounds already scored are re-scored with scorer.score (history and best
rebuilt) only for papers that are not running.  Safe while the orchestrator runs.

    python3 apply_audit.py BATCH_ROOT SEALED_ROOT AUDIT.json [--apply]
AUDIT.json: {"KEY": {"T1": "reason", "T4": {"tol_abs": 0.3, "why": "..."}}, ...}  -- a string excludes the target,
a dict replaces its tolerance (tol_rel/tol_abs; the other one is removed) and marks it tol_fixed.  {} just re-scores.
"""
import json, shutil, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import orchestrator as O  # noqa: E402
import scorer  # noqa: E402

root, sealed, audit_p = (Path(a).expanduser() for a in sys.argv[1:4])
apply = "--apply" in sys.argv
audit = json.loads(audit_p.read_text())
for key, excl in audit.items():
    pp = O.Paper(root, sealed, key)
    tp = pp.prep / "targets.json"
    if not tp.exists():
        print(key, "no targets.json"); continue
    t = json.loads(tp.read_text())
    ids = {str(x.get("id")) for x in t.get("targets", [])}
    hit = {k: v for k, v in excl.items() if k in ids and isinstance(v, str)}
    tolfix = {k: v for k, v in excl.items() if k in ids and isinstance(v, dict)}
    for x in t.get("targets", []):
        i = str(x.get("id"))
        if i in hit:
            x["audit_excluded"] = hit[i][:300]
        if i in tolfix:
            x.setdefault("tol_prep", {"tol_rel": x.get("tol_rel"), "tol_abs": x.get("tol_abs")})
            x.pop("tol_rel", None); x.pop("tol_abs", None)
            for f in ("tol_rel", "tol_abs"):
                if tolfix[i].get(f) is not None:
                    x[f] = tolfix[i][f]
            x["tol_fixed"] = (tolfix[i].get("why") or "audit")[:200]
    counted = sum(1 for x in t.get("targets", []) if not x.get("audit_excluded"))
    st = pp.status()
    print(f"{key}: exclude {sorted(hit)}, tolerance {sorted(tolfix)} -> {counted} counted targets; state {st.get('stage')}/{st.get('state')}")
    if not apply:
        continue
    if not (pp.prep / "targets_preaudit.json").exists():
        shutil.copy2(tp, pp.prep / "targets_preaudit.json")
    tp.write_text(json.dumps(t, ensure_ascii=False, indent=1))
    pp.update(n_targets=counted, n_targets_prep=len(t.get("targets", [])),
              audit_excluded=sorted(str(x.get("id")) for x in t.get("targets", []) if x.get("audit_excluded")))
    if hit or tolfix:
        pp.event(f"独立核查：{len(hit)} 个目标不计分（核心输入缺失、读图有误或抄录输入），{len(tolfix)} 个目标容差修正，计分目标 {counted} 个")
    if st.get("state") == "running":
        continue  # the next rounds use the new targets; re-score this paper after it finishes
    hist = st.get("history") or []
    if not hist:
        continue
    best = None
    for h in hist:
        rd = pp.rounds / h["tag"]
        if not (rd / "results.json").exists():
            continue
        old = O.jload(rd / "score.json", {}) or {}
        sc = scorer.score(tp, rd / "results.json", rd / "code")
        for k in ("tier", "round", "codex", "rerun", "sealed_access"):
            if k in old:
                sc[k] = old[k]
        O.jdump(rd / "score.json", sc)
        h.update(verdict=sc["verdict"], score=sc["score"], n_ok=sc["n_ok"], n=sc["n_targets"])
        if best is None or sc["score"] > best["score"] or (sc["score"] == best["score"] and sc["verdict"] == "reproduced" and best["verdict"] != "reproduced"):  # ties: earliest (blindest) round
            best = {"tag": h["tag"], "tier": h["tier"], "score": sc["score"], "verdict": sc["verdict"], "n_ok": sc["n_ok"], "n": sc["n_targets"]}
    upd = {"history": hist, "best": best}
    if st.get("stage") == "done":
        if counted < 3:
            upd.update(state="skipped", skip_reason=f"独立核查后只剩 {counted} 个可公平核对的目标（其余依赖缺失的核心输入），待补充后处理")
        elif best:
            upd["state"] = best["verdict"]
    pp.update(**upd)
    print(f"   re-scored: best {best and best['tag']} {best and best['n_ok']}/{best and best['n']} -> {upd.get('state', st.get('state'))}")
    try:
        O.build_summary(pp)
    except Exception as e:  # noqa: BLE001
        print("   summary:", e)
