"""Write the standard-condition-suite wording into curation_v2/papers/<key>.json (ies_scenarios) for papers whose
ies134_results.json was rerun on the suite (docs/design/IES134_condition_suite.md).

    python studio/web/tools/apply_suite_scenarios.py --root ../batch_runs [--keys K1,K2]   (default: every paper
                                                                                          whose results carry "suite")

Per suite key present in the results (plain or ``adapted_<key>``) the description comes from
kit/ies134/conditions/suite.json (desc_zh).  Old texts of these keys are replaced, because the old load_0.8 /
load_1.2 runs often scaled other quantities; the old ``base`` text is kept (base did not change) unless missing.
Non-suite keys keep their texts.  The previous file is kept once as papers/<key>.json.pre_suite.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

ADAPTED_PREFIX = "在修改后的 IES134 上（改动见“修改说明”）："


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--keys", default="")
    a = ap.parse_args()
    root = Path(a.root)
    suite = json.loads((root / "kit" / "ies134" / "conditions" / "suite.json").read_text())
    desc = {c["key"]: c["desc_zh"] for c in suite["conditions"]}
    keys = [k for k in a.keys.split(",") if k] or sorted(p.parent.parent.name for p in root.glob("papers/*/ies134/ies134_results.json"))
    for key in keys:
        res = json.loads((root / "papers" / key / "ies134" / "ies134_results.json").read_text())
        if not res.get("suite"):
            if a.keys:
                print(f"{key}: results carry no suite field, skipped")
            continue
        cur_p = root / "curation_v2" / "papers" / f"{key}.json"
        cur = json.loads(cur_p.read_text()) if cur_p.exists() else {"key": key}
        if cur_p.exists() and not cur_p.with_suffix(".json.pre_suite").exists():
            shutil.copy2(cur_p, cur_p.with_suffix(".json.pre_suite"))
        sc = dict(cur.get("ies_scenarios") or {})
        n = 0
        for ck in (res.get("cases") or {}):
            base_key = ck[len("adapted_"):] if ck.startswith("adapted_") else ck
            if base_key not in desc:
                continue
            if ck == "base" and sc.get("base"):
                continue
            sc[ck] = (ADAPTED_PREFIX if ck != base_key else "") + desc[base_key]
            n += 1
        cur["ies_scenarios"] = sc
        cur["ies_suite"] = res["suite"]
        cur_p.write_text(json.dumps(cur, ensure_ascii=False, indent=1))
        print(f"{key}: {n} suite descriptions written")


if __name__ == "__main__":
    main()
