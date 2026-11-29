"""Bitwise comparison of legacy workspaces (legacy_ws.mat) across repeated runs and machines."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np
import scipy.io as sio

# Variables that legitimately differ between runs: wall-clock stamps and run-specific paths.
RUN_SPECIFIC = {
    "t0": "tic() start stamp (uint64 clock value), MAIN.m `t0 = tic` in the runner",
    "legacy_wall_s": "elapsed wall time of the MAIN.m numerical section (runner)",
    "E_results.et": "MATPOWER runpf elapsed time",
    "ctx_out_mat": "output path (runner)",
    "out_mat": "output path (runner argument)",
    "demo_dir": "scratch copy path (runner argument)",
    "ctx_file": "per-run context file path (runner >= 1b023e45)",
    "mp": "MATPOWER install path (machine-specific)",
    "abc_override": "runner argument (empty, or 1 when abc was passed explicitly)",
}


def flatten(d, prefix=""):
    """Yield (dotted name, numpy array or str) for a loadmat(struct_as_record=True) dict."""
    for k in sorted(d):
        if k.startswith("__"):
            continue
        v = d[k]
        name = f"{prefix}{k}"
        if isinstance(v, np.ndarray) and v.dtype.names:
            rec = v.ravel()[0] if v.size else None
            if rec is None:
                yield name, np.array([])
                continue
            yield from flatten({n: rec[n] for n in v.dtype.names}, name + ".")
        elif isinstance(v, np.ndarray) and v.dtype == object:
            if v.size == 1:
                inner = v.ravel()[0]
                if isinstance(inner, np.ndarray) and inner.dtype.names:
                    yield from flatten({k: inner}, prefix)
                else:
                    yield name, inner
            else:
                yield name, v
        else:
            yield name, v


def canonical_bytes(v) -> bytes:
    if isinstance(v, np.ndarray):
        if v.dtype.kind == "U":
            return ("U:" + "".join(v.ravel().tolist())).encode()
        if v.dtype.names:
            return repr(v).encode()
        a = np.ascontiguousarray(v)
        return f"{a.dtype.str}|{a.shape}|".encode() + a.tobytes()
    return repr(v).encode()


def var_hashes(path: str | Path) -> dict:
    d = sio.loadmat(str(path), squeeze_me=False, struct_as_record=True)
    out = {}
    for name, v in flatten(d):
        if isinstance(v, np.ndarray) and v.dtype.names:  # nested struct inside object
            for n2, v2 in flatten({name: v}):
                out[n2] = hashlib.sha256(canonical_bytes(v2)).hexdigest()
            continue
        out[name] = hashlib.sha256(canonical_bytes(v)).hexdigest()
    return out


def numeric_vars(path: str | Path) -> dict:
    d = sio.loadmat(str(path), squeeze_me=False, struct_as_record=True)
    out = {}
    for name, v in flatten(d):
        if isinstance(v, np.ndarray) and v.dtype.kind in "fiub" and not v.dtype.names:
            out[name] = v
    return out


def compare_runs(paths: dict) -> dict:
    """paths: run label -> legacy_ws.mat.  Returns summary dict (JSON-serialisable)."""
    labels = list(paths)
    H = {k: var_hashes(p) for k, p in paths.items()}
    allvars = sorted(set().union(*[set(h) for h in H.values()]))
    ref = labels[0]
    per_var = []
    for v in allvars:
        hs = {k: H[k].get(v) for k in labels}
        distinct = sorted(set(x for x in hs.values() if x is not None))
        present = [k for k in labels if hs[k] is not None]
        per_var.append({
            "var": v, "n_present": len(present), "n_distinct": len(distinct),
            "run_specific": v in RUN_SPECIFIC,
            "groups": {h[:12]: [k for k in labels if hs[k] == h] for h in distinct},
        })
    # numeric diffs for variables that differ but are not run-specific
    N = {k: numeric_vars(p) for k, p in paths.items()}
    diffs = []
    for row in per_var:
        if row["n_distinct"] > 1 and not row["run_specific"]:
            v = row["var"]
            a = N[ref].get(v)
            for k in labels[1:]:
                b = N[k].get(v)
                if a is None or b is None or a.shape != b.shape:
                    diffs.append({"var": v, "run": k, "note": "missing or shape differs"})
                    continue
                d = np.abs(a.astype(float) - b.astype(float))
                if d.size and np.nanmax(np.where(np.isnan(d), np.inf, d)) > 0:
                    scale = max(float(np.nanmax(np.abs(a.astype(float)))), 1e-300)
                    diffs.append({"var": v, "run": k, "max_abs": float(np.nanmax(d)),
                                  "max_abs_over_max_ref": float(np.nanmax(d)) / scale,
                                  "n_elem_diff": int((d > 0).sum())})
    nonspecific = [r for r in per_var if not r["run_specific"]]
    return {
        "runs": labels,
        "n_vars": len(allvars),
        "n_vars_compared": len(nonspecific),
        "n_vars_identical_all_runs": sum(1 for r in nonspecific if r["n_distinct"] == 1 and r["n_present"] == len(labels)),
        "vars_differing": [r for r in nonspecific if r["n_distinct"] > 1 or r["n_present"] != len(labels)],
        "run_specific_vars": {r["var"]: {"n_distinct": r["n_distinct"], "why": RUN_SPECIFIC[r["var"]]}
                              for r in per_var if r["run_specific"]},
        "numeric_diffs_vs_" + ref: diffs,
    }


_TIME_RE = re.compile(r"(Elapsed time|Converged in|seconds|elapsed)", re.I)


def normalized_log(path: str | Path) -> str:
    """octave.log without lines that carry wall-clock times."""
    txt = Path(path).read_text(errors="replace", encoding="utf-8").splitlines()
    keep = [ln for ln in txt if not _TIME_RE.search(ln)]
    return "\n".join(keep)


def parse_time_v(path: str | Path) -> dict:
    out = {}
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln.startswith("User time"):
            out["user_s"] = float(ln.split(":")[-1])
        elif ln.startswith("System time"):
            out["sys_s"] = float(ln.split(":")[-1])
        elif ln.startswith("Percent of CPU"):
            out["cpu_pct"] = float(ln.split(":")[-1].strip().rstrip("%"))
        elif ln.startswith("Maximum resident set size"):
            out["max_rss_kb"] = int(ln.split(":")[-1])
        elif ln.startswith("Elapsed (wall clock)"):
            t = ln.split("):")[-1].strip()
            parts = [float(x) for x in t.split(":")]
            out["elapsed_s"] = sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
    return out


def run_record(run_dir: str | Path) -> dict:
    run_dir = Path(run_dir)
    rec = {"run_dir": str(run_dir)}
    pw = run_dir / "process_wall.json"
    if pw.exists():
        rec.update(json.loads(pw.read_text(encoding="utf-8")))
    tv = run_dir / "time_v.txt"
    if tv.exists():
        rec.update(parse_time_v(tv))
    m = run_dir / "legacy_ws.mat"
    if m.exists():
        d = sio.loadmat(str(m), squeeze_me=True, struct_as_record=True)
        rec["legacy_wall_s"] = float(d["legacy_wall_s"])
        try:
            rec["runpf_et_s"] = float(d["E_results"]["et"].item())
        except Exception:  # noqa: BLE001
            pass
        for k in ("Iter_C", "Iter_H", "Iter_G"):
            rec[k] = int(d[k])
    lb = run_dir / "loadavg_before.txt"
    if lb.exists():
        rec["loadavg_1min_before"] = float(lb.read_text(encoding="utf-8").split()[0])
    return rec
