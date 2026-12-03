"""Score a reproduction attempt against the sealed targets of one paper.

Inputs
  targets.json  written by the prep agent (sealed; the coder never sees it in tier A)
  results.json  written by the coder in its workspace

Verdicts (fixed rule, the same for every paper)
  reproduced  >= 60 % of the numeric targets inside tolerance
  partial     >= 30 %
  failed      otherwise (or results.json missing / unreadable)

Claims: for each paper claim (method vs baseline on one metric) we check whether the
coder's own numbers point the same way as the paper says.  The verdict is our evidence,
not the paper's.

A hard-code scan looks for target values written as literals in the coder's source files;
hits are reported (flag), they do not change the score by themselves.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path

PASS_FRAC = 0.60
PARTIAL_FRAC = 0.30
DEFAULT_TOL_REL = 0.05


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(float(x)) else None
    if isinstance(x, str):
        m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", x.replace(",", ""))
        return float(m.group(0)) if m else None
    if isinstance(x, dict):
        for k in ("value", "val", "v"):
            if k in x:
                return _num(x[k])
    return None


_V_RE = re.compile(r"(?i:voltage|magnitude)|\|V\||\bV(_?[A-Za-z0-9]{0,4})?\b")  # V token is case-sensitive
_V_NOT = re.compile(r"angle|phase|theta|deg|\u03b8|current|error|mae|mape|rmse|deviation|violation|loss", re.I)
_PU_RE = re.compile(r"p\.?u\b|\bpu\b|per.unit", re.I)


def _flat_start_tol(t, rel, ab):
    """A per-unit voltage magnitude whose tolerance band contains 1.0 p.u. is passed by a flat start that solved
    nothing: tighten it to an absolute 0.005 p.u. (half the distance to 1.0 when the value is closer than that)."""
    v = _num(t.get("value"))
    q = f"{t.get('quantity') or ''} {t.get('unit') or ''}"
    # the exclusion words judge the measured quantity itself, not a context clause such as "(slack bus at 1.05 p.u., zero angle)"
    head = re.sub(r"\([^()]*\)|（[^（）]*）", " ", str(t.get("quantity") or ""))
    if v is None or not (0.85 <= abs(v) <= 1.15 and _V_RE.search(q) and not _V_NOT.search(head) and _PU_RE.search(q)):
        return rel, ab
    band = (ab or 0.0) + (rel or 0.0) * abs(v)
    if abs(1.0 - abs(v)) > band:
        return rel, ab
    d = abs(1.0 - abs(v))
    return None, (0.005 if d > 0.005 else max(d / 2, 0.0005))


def _tol(t):
    kind = (t.get("kind") or "").lower()
    rel = t.get("tol_rel")
    ab = t.get("tol_abs")
    if rel is None and ab is None:
        if kind in ("count", "iterations", "integer"):
            v = abs(_num(t.get("value")) or 0)
            ab = max(1.0, round(0.2 * v))
        else:
            rel = DEFAULT_TOL_REL
    if not t.get("tol_fixed"):
        rel, ab = _flat_start_tol(t, rel, ab)
    return (float(rel) if rel is not None else None, float(ab) if ab is not None else None)


def match(target, got):
    if target.get("audit_excluded"):  # independent prep audit: not a fair target (core input missing, input copy, ...)
        return {"status": "skip", "reason": "audit: " + str(target.get("audit_excluded"))}
    ref = _num(target.get("value"))
    val = _num(got)
    if ref is None:
        return {"status": "skip", "reason": "target has no numeric value"}
    if val is None:
        return {"status": "missing"}
    rel, ab = _tol(target)
    err = abs(val - ref)
    relerr = err / abs(ref) if ref != 0 else (0.0 if err == 0 else math.inf)
    ok = False
    if ab is not None and err <= ab + 1e-12:
        ok = True
    if rel is not None and (relerr <= rel + 1e-12 or (ref == 0 and err <= 1e-9)):
        ok = True
    return {"status": "ok" if ok else "off", "ref": ref, "got": val, "abs_err": err,
            "rel_err": relerr if math.isfinite(relerr) else None, "tol_rel": rel, "tol_abs": ab}


def _claim_value(entry, side):
    if entry is None:
        return None
    if isinstance(entry, dict):
        for k in (side, side.lower(), side.upper()):
            if k in entry:
                return _num(entry[k])
    return None


def judge_claims(targets, results):
    out = []
    got_claims = (results or {}).get("claims") or {}
    for c in targets.get("claims", []):
        cid = c.get("id")
        g = got_claims.get(cid)
        p = _claim_value(g, "proposed")
        b = _claim_value(g, "baseline")
        direction = (c.get("direction") or "lower_better").lower()
        rec = {"id": cid, "statement": c.get("statement"), "metric": c.get("metric"),
               "paper": c.get("paper_values"), "ours": {"proposed": p, "baseline": b}}
        if p is None or b is None:
            rec["verdict"] = "not_measured"
        else:
            if direction.startswith("higher"):
                better = p > b
            else:
                better = p < b
            same = (abs(p - b) <= 1e-9 * max(1.0, abs(b)))
            rec["ratio"] = (p / b) if b not in (0, None) else None
            rec["verdict"] = "supported" if better else ("tie" if same else "not_supported")
        out.append(rec)
    return out


NUM_LIT = re.compile(r"(?<![\w.])[-+]?\d+\.\d{2,}(?:[eE][-+]?\d+)?(?![\w.])")


def hardcode_scan(work: Path, targets):
    vals = []
    for t in targets.get("targets", []):
        v = _num(t.get("value"))
        if v is None or abs(v) < 1e-12:
            continue
        s = "%.12g" % v  # as printed: repr(0.22000000000000003) would count 17 digits
        # only distinctive values: at least 3 significant digits after removing trailing zeros
        digits = re.sub(r"[^0-9]", "", s).strip("0")
        if len(digits) >= 3:
            vals.append((t.get("id"), v))
    hits = []
    if not vals:
        return hits
    for p in work.rglob("*"):
        if p.suffix.lower() not in (".py", ".m", ".jl", ".ipynb") or not p.is_file():
            continue
        rel = p.relative_to(work).parts
        if any(part.startswith(".") for part in rel) or (rel and rel[0] == "paper"):
            continue  # paper/: the paper and supplied inputs given to the agent, not code the agent wrote
        try:
            txt = p.read_text(errors="ignore")
        except Exception:
            continue
        for m in NUM_LIT.finditer(txt):
            try:
                x = float(m.group(0))
            except ValueError:
                continue
            for tid, v in vals:
                if abs(x - v) <= 1e-9 * max(1.0, abs(v)):
                    line = txt.count("\n", 0, m.start()) + 1
                    hits.append({"target": tid, "file": p.relative_to(work).as_posix(), "line": line, "literal": m.group(0)})
    return hits[:50]


def score(targets_path, results_path, work_dir=None):
    targets = json.loads(Path(targets_path).read_text())
    res = None
    err = None
    rp = Path(results_path)
    if rp.exists():
        try:
            res = json.loads(rp.read_text())
        except Exception as e:  # noqa: BLE001
            err = f"results.json unreadable: {e}"
    else:
        err = "results.json missing"
    got = (res or {}).get("targets") or {}
    calibrated = set(map(str, (res or {}).get("calibrated_targets") or []))
    rows = []
    n_ok = n_num = 0
    for t in targets.get("targets", []):
        m = match(t, got.get(t.get("id")))
        m.update({"id": t.get("id"), "quantity": t.get("quantity"), "unit": t.get("unit")})
        if str(t.get("id")) in calibrated and m["status"] != "skip":
            m["calibrated"] = True          # fitted against this target: shown, not counted as evidence
        rows.append(m)
        if m["status"] != "skip" and not m.get("calibrated"):
            n_num += 1
            n_ok += m["status"] == "ok"
    frac = (n_ok / n_num) if n_num else 0.0
    if res is None or n_num == 0:
        verdict = "failed"
    elif frac >= PASS_FRAC:
        verdict = "reproduced"
    elif frac >= PARTIAL_FRAC:
        verdict = "partial"
    else:
        verdict = "failed"
    if verdict == "reproduced" and calibrated and n_num < 3:
        verdict = "partial"                 # too few independent targets left after calibration
    out = {"verdict": verdict, "score": round(frac, 4), "n_ok": n_ok, "n_targets": n_num,
           "rows": rows, "claims": judge_claims(targets, res), "error": err,
           "calibrated_targets": sorted(calibrated),
           "missing": [r["id"] for r in rows if r["status"] == "missing"]}
    if work_dir:
        out["hardcode_hits"] = hardcode_scan(Path(work_dir), targets)
    return out


if __name__ == "__main__":
    t, r = sys.argv[1], sys.argv[2]
    w = sys.argv[3] if len(sys.argv) > 3 else None
    print(json.dumps(score(t, r, w), indent=1, ensure_ascii=False))
