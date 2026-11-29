"""Mirror requeue.py's archiving in the local batch mirror: papers/<key>/{rounds,ies134,work,summary.json} ->
papers/<key>/runs_prev/<n>/ with the next free n (sync.py does not delete files, so stale rounds would linger).
    python3 archive_local.py BATCH_RUNS KEY [KEY ...]"""
import shutil, sys
from pathlib import Path

root = Path(sys.argv[1])
for k in sys.argv[2:]:
    d = root / "papers" / k
    subs = [s for s in ("rounds", "ies134", "work", "summary.json") if (d / s).exists()]
    if not subs:
        print(k, "nothing to archive"); continue
    n = 1
    while (d / "runs_prev" / str(n)).exists():
        n += 1
    dst = d / "runs_prev" / str(n); dst.mkdir(parents=True)
    for s in subs:
        shutil.move(str(d / s), str(dst / s))
    print(k, "->", dst.relative_to(root), subs)
