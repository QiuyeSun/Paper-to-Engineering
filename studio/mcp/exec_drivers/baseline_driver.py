"""Subprocess driver: execute one class-baseline package entry baseline.run(scenario_id) inside a temp copy.

Started by studio/mcp/execution.py with the execution interpreter, cwd = <tmp>/work, the package copied to
<tmp>/kit/baselines/<id>.  Writes one JSON file: the package's own return value plus the identity of every module
that was actually imported from the temp copy (path relative to the temp root, sha256), so that the caller can prove
which code produced the numbers.  Nothing outside the temp root is written by this driver.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
import time
from pathlib import Path


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean(o):
    try:
        import numpy as np
    except Exception:          # pragma: no cover
        np = None
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if np is not None:
        if isinstance(o, np.ndarray):
            return _clean(o.tolist())
        if isinstance(o, np.generic):
            return _clean(o.item())
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, (str, int, bool)) or o is None:
        return o
    return repr(o)[:200]


def loaded_modules(root: Path, forbid: list) -> dict:
    inside, forbidden = [], []
    for name, m in sorted(sys.modules.items()):
        f = getattr(m, "__file__", None)
        if not f:
            continue
        p = Path(f).resolve()
        if any(str(p).startswith(x) for x in forbid):
            forbidden.append({"module": name, "file": str(p)})
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        if p.suffix == ".py" and p.is_file():
            inside.append({"module": name, "file": rel.as_posix(), "sha256": _sha(p)})
    return {"under_temp_root": inside, "from_forbidden_roots": forbidden}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--forbid", action="append", default=[])
    a = ap.parse_args()
    root = Path(a.root).resolve()
    pkg = Path(a.pkg).resolve()
    sys.path.insert(0, str(pkg))
    out = {"driver": "baseline_driver/1", "scenario": a.scenario, "python": sys.version.split()[0],
           "platform": platform.platform()}
    t0 = time.perf_counter()
    try:
        import baseline                                             # the package's unified interface
        t1 = time.perf_counter()
        res = baseline.run(a.scenario)
        t2 = time.perf_counter()
        out.update(ok=True, result=_clean(res), import_s=t1 - t0, run_s=t2 - t1,
                   entry={"callable": "baseline.run", "file": Path(baseline.__file__).resolve().relative_to(root).as_posix()})
    except Exception as exc:                                        # reported, never replaced by another engine
        import traceback
        out.update(ok=False, error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc()[-4000:],
                   run_s=time.perf_counter() - t0)
    vers = {}
    for m in ("numpy", "scipy", "pandas", "numba", "matplotlib"):
        mod = sys.modules.get(m)
        if mod is not None:
            vers[m] = getattr(mod, "__version__", None)
    out["versions"] = vers
    out["modules"] = loaded_modules(root, [str(Path(x).resolve()) for x in a.forbid])
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(json.dumps({"ok": out["ok"], "run_s": out.get("run_s")}))


if __name__ == "__main__":
    main()
