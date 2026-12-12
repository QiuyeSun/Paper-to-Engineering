"""Standalone solve-host operations. Sent as source so the host needs no Studio installation."""
import csv
import importlib.metadata
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def attachment(p):
    status = "unparsed"
    try:
        ext = p.suffix.lower()
        if ext == ".json":
            json.loads(p.read_text(encoding="utf-8-sig"))
        elif ext == ".csv":
            with p.open(encoding="utf-8-sig", newline="") as f:
                rows = csv.reader(f, strict=True)
                width = len(next(rows))
                if not width or any(len(r) != width for r in rows if r):
                    raise ValueError("inconsistent columns")
        elif ext in (".md", ".txt", ".tex"):
            p.read_text(encoding="utf-8")
        else:
            return status
        return "parsed" if p.stat().st_size else "empty"
    except (OSError, ValueError, csv.Error, StopIteration):
        return "failed"


def probe():
    versions = {}
    for name in "numpy scipy pandas matplotlib pandapower networkx numba".split():
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    sparse = {"ok": False}
    try:
        import numpy as np
        from scipy.sparse import diags
        from scipy.sparse.linalg import spsolve
        n = 10000
        a = diags([-1., 4., -1.], [-1, 0, 1], shape=(n, n), format="csr")
        b = np.ones(n)
        start = time.perf_counter()
        x = spsolve(a, b)
        elapsed = time.perf_counter() - start
        err = float(np.linalg.norm(a @ x - b, ord=np.inf))
        sparse.update(ok=err < 1e-9, wall_s=elapsed, residual=err if math.isfinite(err) else None)
    except Exception as e:
        sparse["error"] = str(e)[:200]
    case9 = {"ok": False}
    if versions["pandapower"]:
        try:
            import pandapower as pp
            from pandapower.networks import case9 as network
            net = network()
            pp.runpp(net, algorithm="nr")
            case9.update(ok=bool(net.converged), iterations=int(net._ppc["iterations"]))
        except Exception as e:
            case9["error"] = str(e)[:200]
    else:
        case9["error"] = "not installed"
    files = [{"path": p.as_posix(), "size": p.stat().st_size, "status": attachment(p)}
             for p in sorted(Path("input/attachments").rglob("*")) if not p.is_symlink() and p.is_file()]
    return dict(os=platform.platform(), cpu_threads=os.cpu_count() or 1, python=platform.python_version(),
                packages=versions, sparse=sparse, case9=case9, attachments=files)


CLOCK = re.compile(r"wall_?(?:time|clock|s$)|elapsed|run_?time(?:_(?:s|ms|sec|seconds))?$|cpu_?time|solve_time|solver_time|timestamp|耗时|用时"
                   r"|median(?:_time)?_(?:s|ms|sec|seconds)$", re.I)


def numbers(value, path=()):
    """Every number with its path; a measured run time is no result and differs between two runs."""
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise ValueError("nonfinite result")
        yield path, value
    elif isinstance(value, (list, dict)):
        for k, v in (enumerate(value) if isinstance(value, list) else value.items()):
            if isinstance(k, str) and CLOCK.search(k):
                continue
            yield from numbers(v, path + (k,))


def clocks(value, path=""):
    """The fields left out of the comparison, so that the record shows them."""
    if isinstance(value, (list, dict)):
        for k, v in (enumerate(value) if isinstance(value, list) else value.items()):
            if isinstance(k, str) and CLOCK.search(k):
                yield f"{path}{k}"
            else:
                yield from clocks(v, f"{path}{k}/")


def compare(a, b):
    left, right = dict(numbers(a)), dict(numbers(b))
    if not left or left.keys() != right.keys():
        return None
    # residuals near machine zero are compared on an absolute floor: 1e-13 against 3e-13 is agreement, not a 200 % change
    return max(abs(v - right[k]) / max(abs(v), abs(right[k]), 1e-6) if v != right[k] else 0. for k, v in left.items())


def rerun():
    start = time.monotonic()
    diff, skipped = None, []
    work = Path("out/work")
    try:
        original = json.loads((work / "results.json").read_text(encoding="utf-8"))
        skipped = sorted(set(clocks(original)))[:50]
        if any(p.is_symlink() for p in work.rglob("*")):
            raise ValueError("unexpected link")
        with tempfile.TemporaryDirectory(dir=".") as td:
            dst = Path(td) / work
            shutil.copytree(work, dst, ignore=shutil.ignore_patterns("figures", "results.json", "__pycache__"))
            env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}
            env.update(MPLBACKEND="Agg", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
            subprocess.run([sys.executable, "out/work/code/run_case.py"], cwd=td, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600, check=True)
            diff = compare(original, json.loads((dst / "results.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, OverflowError, subprocess.SubprocessError):
        pass
    return dict(ok=diff is not None and diff <= 1e-6, max_rel_diff=diff, wall_s=round(time.monotonic() - start, 3), run_times_not_compared=skipped)


if __name__ == "__main__":
    print(json.dumps({"probe": probe, "rerun": rerun}[sys.argv[1]](), allow_nan=False))
