"""usage: python -I build_entry_cli.py <inputs.json> <legacy_demo_dir> <scratch_demo_dir> <entry_manifest.json>
Builds the DERIVED-LEGACY-INJECT scratch copy (see demo_io.py) from the rows in inputs.json."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_io  # noqa: E402

inp = json.load(open(sys.argv[1], encoding="utf-8"))
man = demo_io.build_entry(sys.argv[2], sys.argv[3], inp["rows"])
man["run_id"] = inp.get("run_id")
json.dump(man, open(sys.argv[4], "w", encoding="utf-8"), indent=0)
assert man["main_sha256_equals_legacy"], "MAIN.m changed"
print("entry ok", inp.get("run_id"))
