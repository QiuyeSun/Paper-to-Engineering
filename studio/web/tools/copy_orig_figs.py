"""Copy the original paper figures that the v2 curation paired with a reproduced figure (and the test-system
diagram) from papers/<key>/src/images/ to papers/<key>/orig/, the only place /files serves them from.
Nothing else under src/ is ever exposed.

usage: python copy_orig_figs.py BATCH_ROOT
"""
import json
import shutil
import sys
from pathlib import Path

root = Path(sys.argv[1])
n_files = n_papers = 0
for f in sorted((root / "curation_v2" / "papers").glob("*.json")):
    key = f.stem
    try:
        cur = json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:
        print("skip", key, e)
        continue
    want = [x.get("orig") for x in cur.get("figures") or [] if x.get("orig") and x.get("match") in ("same", "related")]
    if cur.get("topology") and cur["topology"].get("img"):
        want.append(cur["topology"]["img"])
    pdir = root / "papers" / key
    out = pdir / "orig"
    done = 0
    for rel in want:
        rel = str(rel)
        if not rel.startswith("src/images/") or ".." in rel:
            continue
        src = pdir / rel
        if not src.is_file() or src.is_symlink():
            continue
        out.mkdir(exist_ok=True)
        dst = out / src.name
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copyfile(src, dst)
        done += 1
    n_files += done
    n_papers += bool(done)
print(f"{n_files} figures for {n_papers} papers")
