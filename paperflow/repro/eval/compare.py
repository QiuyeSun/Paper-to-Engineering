"""A7 cross-host consistency of two verdicts of the same frozen run (decision D4, interface I6).

    compare_verdicts(a, b, *, rel=1e-9, abs_floor=0.0) -> {"consistent": bool, "failures": [...], "warnings": [...]}
    main(argv) -> 0 consistent, 1 not consistent, 2 usage       (CLI: python -m paperflow.repro compare A B)

a, b: a verdict file (ai4r-s9-verdict/1, or a JSON document holding one under "verdict", e.g. eval/r<k>/rejudge.json)
or a directory holding verdict.json (eval/r<k>/, result/).  With two directories, two more things are compared:
checks.jsonl (the F2 replay deviations behind the verdict's F2 ratios) and the candidate states the jobs of both
directories stored (jobs/<name>/outcome.json 'state').

Rules:
  identical    exec_status, validation_status, conclusion, qualifier, reasons, paper_id, target, round,
               assumption_set and every digest (candidate, card, ledger, policy, kit, evaluator, inputs); the set of
               checks (id, entry, state), and each check's status, label and binding; claim ids and conclusions;
               published ids, classes and outcomes; non-numeric check values and thresholds
  T1-NUM       numbers (gates_v1 T1-NUM: scalars |a - b| <= rel max(1, |a|), vectors max|a - b| <= rel max(1, max|a|),
               rel 1e-9; the absolute floor this gives is raised to abs_floor when the caller registers a larger one):
               the values and thresholds of the T rows and of the F1, F2*, F3, F5, S, X, SILENT, M, L, P and R checks,
               published 'ours' values, and stored candidate states.  F2 replays: the value is the max ratio of a
               deviation to its threshold, and every threshold embeds the registered round-off floor (F2_floor;
               decision D3's coordinator floor), so the registered floor in ratio units is one threshold: with
               checks.jsonl on both sides the max deviations are compared, the floor raised to the replay's
               registered abs_floor; from verdicts alone two ratios that are both <= 1 (both deviations within the
               registered floor) agree and their difference is a warning, larger ratios are compared by T1-NUM
  status only  AGREE, J, XM and F4 (and the M1.XM / M1.AGREE forms): diagnostic ratios built from round-off-level
               differences; a numeric difference is a warning, never a failure
  warnings     run_id, capability, check evidence (file digests differ across builds), claim evidence text, the P4
               isolation mode (host-specific by construction); host and isolation are not compared (verdict.core)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Mapping, Optional

T1_REL = 1e-9
IDENTICAL_FIELDS = ("exec_status", "validation_status", "conclusion", "qualifier", "reasons", "paper_id", "target",
                    "round", "assumption_set", "candidate_digest", "card_sha256", "ledger_sha256", "policy_sha256",
                    "kit_sha256", "evaluator_sha256", "inputs_sha256", "schema", "tree_digest")
WARN_FIELDS = ("run_id", "capability")
DIAGNOSTIC_LEAVES = ("AGREE", "J", "XM", "F4")
HOST_SPECIFIC_VALUE = ("P4",)


class CompareUsage(ValueError):
    pass


# ============================================================================================ loading
def _load_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def load_side(path) -> dict:
    """{verdict, dir, checks (jsonl records or None)} of one side."""
    p = Path(path)
    d = None
    if p.is_dir():
        d = p
        f = p / "verdict.json"
        if not f.is_file():
            raise CompareUsage(f"{p} holds no verdict.json")
        doc = _load_json(f)
    elif p.is_file():
        doc = _load_json(p)
    else:
        raise CompareUsage(f"{p} does not exist")
    if isinstance(doc, Mapping) and "verdict" in doc and isinstance(doc["verdict"], Mapping) and "checks" not in doc:
        doc = doc["verdict"]
    if not isinstance(doc, Mapping) or "checks" not in doc or "validation_status" not in doc:
        raise CompareUsage(f"{p} is not a verdict")
    checks = None
    if d is not None and (d / "checks.jsonl").is_file():
        checks = [json.loads(ln) for ln in (d / "checks.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    return {"verdict": dict(doc), "dir": d, "checks": checks}


# ============================================================================================ numbers
def is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def t1_ok(a, b, *, rel: float = T1_REL, abs_floor: float = 0.0, scale=None) -> bool:
    """gates_v1 T1-NUM: |a - b| <= rel max(1, |ref|) (ref = a, or `scale` for an element of a vector), or <= abs_floor."""
    ref = abs(float(a)) if scale is None else float(scale)
    d = abs(float(a) - float(b))
    return d <= max(rel * max(1.0, ref), float(abs_floor))


def _leaf(cid: str) -> str:
    base = str(cid).split(":", 1)[0]
    head = base.split(".", 1)[0]
    if head == "M1" and base in ("M1.XM", "M1.AGREE"):
        return base.split(".", 1)[1]
    return head


def _key(c: Mapping) -> tuple:
    return (str(c.get("id")), c.get("entry") or "", c.get("state") or "")


def _keyed(checks) -> dict:
    out, seen = {}, {}
    for c in checks or []:
        k = _key(c)
        n = seen.get(k, 0)
        seen[k] = n + 1
        out[k + ((n,) if n else ())] = c
    return out


def _fmt(k) -> str:
    return "/".join(str(x) for x in k if x not in ("", None))


# ============================================================================================ states
def _flatten(obj, path=""):
    """[(path, value)] of a JSON value; numeric lists stay whole (compared as vectors)."""
    if isinstance(obj, Mapping):
        out = []
        for k in sorted(obj):
            out += _flatten(obj[k], f"{path}.{k}" if path else str(k))
        return out
    if isinstance(obj, list):
        if obj and all(is_num(v) or v is None for v in obj) and any(is_num(v) for v in obj):
            return [(path, list(obj))]
        out = []
        for i, v in enumerate(obj):
            out += _flatten(v, f"{path}[{i}]")
        return out
    return [(path, obj)]


def compare_values(a, b, *, rel: float, abs_floor: float) -> Optional[str]:
    """None when equal / within T1-NUM, else a short description."""
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"length {len(a)} != {len(b)}"
        nums = [abs(float(x)) for x in a if is_num(x)]
        scale = max(nums) if nums else 0.0
        for i, (x, y) in enumerate(zip(a, b)):
            if is_num(x) and is_num(y):
                if not t1_ok(x, y, rel=rel, abs_floor=abs_floor, scale=scale):
                    return f"[{i}] {x!r} vs {y!r}"
            elif x != y:
                return f"[{i}] {x!r} vs {y!r}"
        return None
    if is_num(a) and is_num(b):
        return None if t1_ok(a, b, rel=rel, abs_floor=abs_floor) else f"{a!r} vs {b!r}"
    return None if a == b else f"{a!r} vs {b!r}"


def compare_states(da: Path, db: Path, *, rel: float, abs_floor: float) -> tuple:
    """(failures, warnings, n) over the jobs both directories hold with a stored candidate state."""
    fails, warns, n = [], [], 0
    ja, jb = Path(da) / "jobs", Path(db) / "jobs"
    if not (ja.is_dir() and jb.is_dir()):
        return fails, warns, 0
    names_a = {p.name for p in ja.iterdir() if (p / "outcome.json").is_file()}
    names_b = {p.name for p in jb.iterdir() if (p / "outcome.json").is_file()}
    only = sorted(names_a ^ names_b)
    if only:
        warns.append(f"jobs on one side only: {only[:10]}")
    for name in sorted(names_a & names_b):
        try:
            sa = (_load_json(ja / name / "outcome.json") or {}).get("state")
            sb = (_load_json(jb / name / "outcome.json") or {}).get("state")
        except (OSError, ValueError) as e:
            fails.append(f"state {name}: unreadable outcome ({type(e).__name__})")
            continue
        if sa is None and sb is None:
            continue
        n += 1
        if (sa is None) != (sb is None):
            fails.append(f"state {name}: present on one side only")
            continue
        fa, fb = dict(_flatten(sa)), dict(_flatten(sb))
        if set(fa) != set(fb):
            fails.append(f"state {name}: components differ ({sorted(set(fa) ^ set(fb))[:5]})")
            continue
        for path in sorted(fa):
            why = compare_values(fa[path], fb[path], rel=rel, abs_floor=abs_floor)
            if why:
                fails.append(f"state {name} {path}: {why} beyond T1-NUM"[:300])
                break
    return fails, warns, n


# ============================================================================================ verdicts
def _f2_detail(side: Mapping) -> dict:
    out = {}
    for c in side.get("checks") or []:
        if str(c.get("id")) == "F2":
            out[_key(c)] = c.get("detail") or {}
    return out


def compare_verdicts(a, b, *, rel: float = T1_REL, abs_floor: float = 0.0) -> dict:
    A, B = load_side(a), load_side(b)
    va, vb = A["verdict"], B["verdict"]
    fails, warns = [], []
    for f in IDENTICAL_FIELDS:
        if va.get(f) != vb.get(f):
            fails.append(f"{f}: {va.get(f)!r} != {vb.get(f)!r}"[:300])
    for f in WARN_FIELDS:
        if va.get(f) != vb.get(f):
            warns.append(f"{f}: {va.get(f)!r} != {vb.get(f)!r}"[:300])
    ka, kb = _keyed(va.get("checks")), _keyed(vb.get("checks"))
    for k in sorted(set(ka) ^ set(kb), key=str):
        fails.append(f"check {_fmt(k)} on one side only")
    f2a, f2b = _f2_detail(A), _f2_detail(B)
    n_num = 0
    for k in sorted(set(ka) & set(kb), key=str):
        ca, cb = ka[k], kb[k]
        name = _fmt(k)
        for f in ("status", "label", "binding", "tier"):
            if ca.get(f) != cb.get(f):
                fails.append(f"check {name} {f}: {ca.get(f)!r} != {cb.get(f)!r}"[:300])
        if ca.get("evidence") != cb.get("evidence"):
            warns.append(f"check {name} evidence differs")
        leaf = _leaf(str(ca.get("id")))
        for f in ("value", "threshold"):
            x, y = ca.get(f), cb.get(f)
            if x == y:
                continue
            if leaf in DIAGNOSTIC_LEAVES:
                warns.append(f"check {name} {f} (diagnostic, status compared only): {x!r} vs {y!r}"[:300])
                continue
            if leaf in HOST_SPECIFIC_VALUE and f == "value":
                warns.append(f"check {name} value (host-specific isolation): {x!r} vs {y!r}"[:300])
                continue
            if not (is_num(x) and is_num(y)):
                fails.append(f"check {name} {f}: {x!r} != {y!r}"[:300])
                continue
            n_num += 1
            floor = abs_floor
            if leaf == "F2" and f == "value" and str(ca.get("id")) == "F2":
                da, db = f2a.get(k[:3]) or {}, f2b.get(k[:3]) or {}
                xa, xb = da.get("max_deviation"), db.get("max_deviation")
                if is_num(xa) and is_num(xb):
                    fl = max(float(abs_floor), float(da.get("abs_floor") or 0.0), float(db.get("abs_floor") or 0.0))
                    if t1_ok(xa, xb, rel=rel, abs_floor=fl):
                        warns.append(f"check {name} F2 ratio {x!r} vs {y!r}; max deviations {xa!r} vs {xb!r} "
                                     f"within T1-NUM (floor {fl:g})"[:300])
                    else:
                        fails.append(f"check {name} F2 max deviation {xa!r} vs {xb!r} beyond T1-NUM (floor {fl:g})"
                                     [:300])
                    continue
                if max(float(x), float(y)) <= 1.0:
                    warns.append(f"check {name} F2 ratio {x!r} vs {y!r}: both deviations within the registered "
                                 f"round-off floor of their thresholds"[:300])
                    continue
            if not t1_ok(x, y, rel=rel, abs_floor=floor):
                fails.append(f"check {name} {f}: {x!r} vs {y!r} beyond T1-NUM"[:300])
    cla = {c.get("id"): c for c in va.get("claims") or []}
    clb = {c.get("id"): c for c in vb.get("claims") or []}
    if set(cla) != set(clb):
        fails.append(f"claims differ: {sorted(set(cla) ^ set(clb), key=str)}")
    for cid in sorted(set(cla) & set(clb), key=str):
        if cla[cid].get("conclusion") != clb[cid].get("conclusion"):
            fails.append(f"claim {cid}: {cla[cid].get('conclusion')} != {clb[cid].get('conclusion')}")
        elif cla[cid].get("evidence") != clb[cid].get("evidence"):
            warns.append(f"claim {cid} evidence text differs")
    pa = {p.get("id"): p for p in va.get("published") or []}
    pb = {p.get("id"): p for p in vb.get("published") or []}
    if set(pa) != set(pb):
        fails.append(f"published ids differ: {sorted(set(pa) ^ set(pb), key=str)}")
    for pid in sorted(set(pa) & set(pb), key=str):
        x, y = pa[pid], pb[pid]
        for f in ("class", "outcome", "paper", "tol"):
            if x.get(f) != y.get(f):
                fails.append(f"published {pid} {f}: {x.get(f)!r} != {y.get(f)!r}"[:300])
        why = compare_values(x.get("ours"), y.get("ours"), rel=rel, abs_floor=abs_floor)
        if why:
            fails.append(f"published {pid} ours: {why} beyond T1-NUM"[:300])
    n_states = 0
    if A["dir"] is not None and B["dir"] is not None:
        sf, sw, n_states = compare_states(A["dir"], B["dir"], rel=rel, abs_floor=abs_floor)
        fails += sf
        warns += sw
    return {"consistent": not fails, "failures": fails, "warnings": warns,
            "compared": {"checks": len(set(ka) & set(kb)), "numbers": n_num, "claims": len(set(cla) & set(clb)),
                         "published": len(set(pa) & set(pb)), "states": n_states},
            "rule": {"rel": rel, "abs_floor": abs_floor, "diagnostic_leaves": list(DIAGNOSTIC_LEAVES)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m paperflow.repro.eval.compare",
                                 description="A7: cross-host consistency of two verdicts (decision D4)")
    ap.add_argument("a", help="verdict file or a directory holding verdict.json")
    ap.add_argument("b", help="verdict file or a directory holding verdict.json")
    ap.add_argument("--abs-floor", type=float, default=0.0,
                    help="raise T1-NUM's absolute floor (1e-9) to this registered round-off floor")
    ap.add_argument("--out", default=None, help="also write the report as JSON")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code not in (0, None) else 0
    try:
        rep = compare_verdicts(Path(args.a), Path(args.b), abs_floor=args.abs_floor)
    except (CompareUsage, ValueError) as e:
        print(f"compare: {e}", file=sys.stderr)
        return 2
    text = json.dumps(rep, indent=1, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if rep["consistent"] else 1


if __name__ == "__main__":
    sys.exit(main())
