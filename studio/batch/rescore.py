"""Re-score recorded rounds with the current scorer (run on the compute server, orchestrator stopped).

    python rescore.py --root ~/ai4r-batch [--calibrated KEY:TAG:T1,T4 ...]

--calibrated writes the given target ids into that round's results.json `calibrated_targets`
(for rounds recorded before the field existed; the ids come from the round's ASSUMPTIONS.md).
History, best round and summary.json are rebuilt from the new scores.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import orchestrator as O  # noqa: E402
import scorer  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path.home() / "ai4r-batch"))
    ap.add_argument("--sealed", default=str(Path.home() / "ai4r-batch-sealed"))
    ap.add_argument("--calibrated", nargs="*", default=[])
    a = ap.parse_args()
    root, sealed = Path(a.root).expanduser(), Path(a.sealed).expanduser()
    for spec in a.calibrated:
        key, tag, ids = spec.split(":")
        rp = root / "papers" / key / "rounds" / tag / "results.json"
        d = json.loads(rp.read_text())
        d["calibrated_targets"] = [x for x in ids.split(",") if x]
        rp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
        print("calibrated", key, tag, d["calibrated_targets"])
    for pdir in sorted((root / "papers").iterdir()):
        pp = O.Paper(root, sealed, pdir.name)
        st = pp.status()
        hist = st.get("history") or []
        if not hist or not (pp.prep / "targets.json").exists():
            continue
        changed = False
        best = None
        for h in hist:
            rd = pp.rounds / h["tag"]
            if not (rd / "results.json").exists():
                continue
            old = O.jload(rd / "score.json", {}) or {}
            sc = scorer.score(pp.prep / "targets.json", rd / "results.json", rd / "code")
            for k in ("tier", "round", "codex", "rerun", "sealed_access"):
                if k in old:
                    sc[k] = old[k]
            O.jdump(rd / "score.json", sc)
            if (h.get("verdict"), h.get("n_ok"), h.get("n")) != (sc["verdict"], sc["n_ok"], sc["n_targets"]):
                print(f"{pp.key} {h['tag']}: {h.get('verdict')} {h.get('n_ok')}/{h.get('n')} -> {sc['verdict']} {sc['n_ok']}/{sc['n_targets']}")
                changed = True
            h.update(verdict=sc["verdict"], score=sc["score"], n_ok=sc["n_ok"], n=sc["n_targets"])
            if best is None or sc["score"] > best["score"] or (sc["score"] == best["score"] and sc["verdict"] == "reproduced" and best["verdict"] != "reproduced"):  # ties: earliest (blindest) round
                best = {"tag": h["tag"], "tier": h["tier"], "score": sc["score"], "verdict": sc["verdict"],
                        "n_ok": sc["n_ok"], "n": sc["n_targets"]}
        if changed:
            upd = {"history": hist, "best": best}
            if st.get("stage") == "done" and st.get("state") in ("reproduced", "partial", "failed"):
                upd["state"] = best["verdict"]
            pp.update(**upd)
            pp.event(f"按新评分规则重评（标定目标不计入）：最佳 {best['tag']} → {best['verdict']}")
            O.build_summary(pp)


if __name__ == "__main__":
    main()
