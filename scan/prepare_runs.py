"""usage: python -I prepare_runs.py <manifest.jsonl> <runs_root> [--only id1,id2] -> prints run dirs (one per line)
Creates <runs_root>/<set>/<run_id>/inputs.json for each manifest line."""
import json
import os
import sys

man, root = sys.argv[1], sys.argv[2]
only = set(sys.argv[4].split(",")) if len(sys.argv) > 4 and sys.argv[3] == "--only" else None
for line in open(man, encoding="utf-8"):
    x = json.loads(line)
    if only and x["run_id"] not in only:
        continue
    d = os.path.join(root, x["set"], x["run_id"])
    os.makedirs(d, exist_ok=True)
    json.dump(x, open(os.path.join(d, "inputs.json"), "w", encoding="utf-8"))
    print(d)
