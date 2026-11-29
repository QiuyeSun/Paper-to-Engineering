"""M tier: hidden metamorphic cases generated after freeze from the committed seeds (binding for selection).

    check_seeds(seed_bytes, policy) -> None          sha256(seed bytes) must equal policy.metamorphic.seed_sha256
    draw(seed_bytes, item, entry_id, policy) -> {"value": ..., "seed_int": int, ...}
    relabel_deviation(state_m, state_o, id_map) -> (max relative deviation, missing names)
    m1_check / m2_check / m3_check / m4_check

Plan items (policy.metamorphic.plan): {id: M1..M4, kind, params, binding}.  Draws come from
sha256(seed || item id || entry id), so they are reproducible but unknown to the agent (seeds live in
$AI4R_S9_SEALED/<id>/seeds.json; only their sha256 is registered; they never enter feedback.json).
  M1 load_scale: factor 1 +- delta, delta = lo + (hi - lo) k / 2^20 in params.delta_range (default [0.01, 0.05])
     with an integer k drawn uniformly in [0, 2^20] (single IEEE operations in Python: bitwise identical on every
     platform; Generator.uniform is fused into one FMA on arm64 builds and not on x86_64, S9 harden REPAIR-C finding
     MATH-7); T, AGREE (vs the derived reference) and XM (formulations) pass, and the state moves beyond Tier A (max
     ratio vs the original > 1).
  M2 relabel: seeded permutation of node, pipe and bus ids (pack.derive returns info.id_map {carrier: {old: new}});
     the candidate's states, mapped back, agree within M2_rel (1e-10, floor 1) and iteration counts are equal.
  M3 start: perturbed start inside the basin (schemes: 'scaled:<s>' with s in [0.97, 1.03]; coordinators: each
     coupling start component moved by (s - 1) max(|x0_i|, params.p_MW); formulations: when the plan registers
     params.x0_vector_fields and params.x0_vector_rel, the candidate's recorded start with each component of those
     fields multiplied by 1 + r_i, r_i in [-rel, rel] from integer draws of the item's seed, reaches the formulation as
     job x0_vector (interface I3; outcome x0_source must be 'vector'); x0_vector_fields may be a list of field groups
     in order of preference, of which the first group the layout holds is perturbed (Liu: heat unknowns, or |V| on a
     state without heat unknowns); else pack.derive's x0 rule, else NA);
     same root at Tier A and F2 passes on that run.
  M4 units: unit / per-unit invariance where the card declares it; states equal within M4_rel, same iterations.
Any failure gives FAIL_PLAUSIBILITY with reason NOT_GENERAL.
"""
from __future__ import annotations

import hashlib
import math
from typing import Mapping, Optional

import numpy as np

from ..api import canonical_name, parse_canonical_name
from . import rules as RU


class SeedMismatch(RuntimeError):
    pass


def check_seeds(seed_bytes: Optional[bytes], policy: Mapping) -> None:
    want = (policy.get("metamorphic") or {}).get("seed_sha256")
    if seed_bytes is None:
        raise SeedMismatch("no metamorphic seeds")
    h = hashlib.sha256(seed_bytes).hexdigest()
    if want and h != want:
        raise SeedMismatch("metamorphic seeds do not match the registered seed_sha256")


def rng_for(seed_bytes: bytes, item_id: str, entry_id: str) -> np.random.Generator:
    h = hashlib.sha256(seed_bytes + b"\0" + item_id.encode() + b"\0" + entry_id.encode()).digest()
    return np.random.default_rng(int.from_bytes(h[:16], "big"))


M1_STEPS = 2 ** 20


def m1_delta(lo: float, hi: float, k: int) -> float:
    """lo + (hi - lo) * (k / 2^20): Python floats, one rounding per operation (no FMA), the same bits everywhere."""
    return float(lo) + (float(hi) - float(lo)) * (int(k) / float(M1_STEPS))


def draw(seed_bytes: bytes, item: Mapping, entry_id: str, policy: Optional[Mapping] = None) -> dict:
    rng = rng_for(seed_bytes, item["id"], entry_id)
    p = item.get("params") or {}
    out = {"item": item["id"], "kind": item.get("kind"), "seed_int": int(rng.integers(0, 2 ** 31 - 1))}
    if item["id"] == "M1":
        lo, hi = p.get("delta_range") or [RU.threshold(policy, "M", "M1_delta_lo"),
                                          RU.threshold(policy, "M", "M1_delta_hi")]
        k = int(rng.integers(0, M1_STEPS, endpoint=True))
        delta = m1_delta(float(lo), float(hi), k)
        sign = 1.0 if rng.random() < 0.5 else -1.0
        out["value"] = 1.0 + sign * delta
        out["k"] = k
    elif item["id"] == "M3":
        lo, hi = p.get("scale_range") or [RU.threshold(policy, "M", "M3_scale_lo"),
                                          RU.threshold(policy, "M", "M3_scale_hi")]
        out["value"] = round(float(rng.uniform(float(lo), float(hi))), 6)
    elif item["id"] == "M4":
        out["value"] = float(p.get("factor", 10.0))
    return out


X0_VECTOR_FILE = "x0.npy"
X0_STEPS = 2 ** 20


def x0_vector_plan(item: Mapping) -> Optional[tuple]:
    """(field groups, rel) of an M3 plan item that injects a start vector into formulations, else None.  A flat
    x0_vector_fields list is one group."""
    p = (item or {}).get("params") or {}
    fields, rel = p.get("x0_vector_fields"), p.get("x0_vector_rel")
    if not fields or rel is None:
        return None
    rel = float(rel)
    if not (0.0 < rel < 1.0):
        raise ValueError(f"M3 x0_vector_rel {rel} outside (0, 1)")
    if all(isinstance(f, (list, tuple)) for f in fields):
        groups = tuple(tuple(str(x) for x in g) for g in fields if g)
    else:
        groups = (tuple(str(f) for f in fields),)
    return groups, rel


def perturbed_start(x0, layout, item: Mapping, draw_: Mapping, offset=None) -> tuple:
    """(x0', info): x0 with every component whose layout name is '<field>[...]' for a field of the first registered
    group the layout holds multiplied by 1 + r_i, r_i = rel k_i / 2^20 with integers k_i drawn uniformly in
    [-2^20, 2^20] from the draw's seed_int (components that are 0 stay 0).  Integer draws and single IEEE operations
    make the vector bitwise identical on every platform: a trusted-only re-judge on another host recomputes the
    job's x0.npy and must find the stored input (Generator.uniform differed by one ulp between macOS arm64 and
    Linux x86_64 numpy builds).  offset (S9 harden round 3, MATH-4; pack.canonical_offset): per-component additive
    offset to the canonical basis (degC temperatures: -273.15 for a Kelvin unknown, +Ta for T - Ta); a component
    with a nonzero offset is moved as (x + offset)(1 + r) - offset, so the physical move does not depend on the
    candidate's temperature basis (components with offset 0 keep the bitwise rule above)."""
    groups, rel = x0_vector_plan(item)
    x0 = np.asarray(x0, dtype=float).reshape(-1)
    names = list(layout.names)
    if len(names) != x0.size:
        raise ValueError(f"start of size {x0.size} for a layout of {len(names)} unknowns")
    off = np.zeros(x0.size) if offset is None else np.asarray(offset, dtype=float).reshape(-1)
    if off.size != x0.size or not np.all(np.isfinite(off)):
        raise ValueError(f"offset of size {off.size} for a start of size {x0.size}")
    fields = groups[0]
    sel = np.zeros(x0.size, dtype=bool)
    for g in groups:
        sel = np.array([any(nm.startswith(f + "[") for f in g) for nm in names], dtype=bool)
        fields = g
        if sel.any():
            break
    k = np.random.default_rng(int(draw_["seed_int"])).integers(-X0_STEPS, X0_STEPS, size=x0.size, endpoint=True)
    r = rel * (k.astype(np.float64) / float(X0_STEPS))
    out = x0.copy()
    plain = sel & (off == 0.0)
    shifted = sel & (off != 0.0)
    out[plain] = x0[plain] * (1.0 + r[plain])
    out[shifted] = (x0[shifted] + off[shifted]) * (1.0 + r[shifted]) - off[shifted]
    moved = int(np.count_nonzero(out != x0))
    rel_max = float(np.max(np.abs(out - x0) / np.maximum(np.abs(x0 + off), 1e-300))) if moved else 0.0
    return out, {"fields": list(fields), "rel": rel, "selected": int(sel.sum()), "perturbed": moved,
                 "max_rel_change": rel_max, "canonical_offset": bool(shifted.any())}


def npy_bytes(v) -> bytes:
    """A 1-D float64 .npy file (no pickle) for job x0_vector."""
    import io
    buf = io.BytesIO()
    np.save(buf, np.ascontiguousarray(np.asarray(v, dtype=np.float64).reshape(-1)), allow_pickle=False)
    return buf.getvalue()


FIELD_FAMILY = {"Va": "bus", "Vm": "bus", "m": "pipe", "f": "pipe", "Ts": "node", "Tr": "node", "p": "node"}


def rename(name: str, id_map: Mapping) -> str:
    """The canonical name after relabelling.  id_map is {carrier: {old: new}} or, as inputs.case.derive writes it
    (INTEG), {'<carrier>.<family>': {old: new}} with family bus | node | pipe (node and pipe ids may overlap)."""
    p = parse_canonical_name(name)
    if p is None:
        return name
    carrier, field, eid = p
    id_map = id_map or {}
    fam = FIELD_FAMILY.get(field)
    mp = id_map.get(f"{carrier}.{fam}") if fam else None
    if mp is None:
        mp = id_map.get(carrier) or {}
    new = mp.get(eid, eid)
    return canonical_name(carrier, field, new)


def relabel_deviation(state_m, state_o, id_map: Optional[Mapping] = None, keep=None) -> tuple:
    """max over the original state's components of |m - o| / max(1, |o|) after renaming ids; missing names.
    keep(name) -> bool restricts the compared components (INTEG: the evaluator passes the quantities that carry a
    Tier A tolerance; gauge pressures rebuilt along a spanning tree depend on the tree a relabelling changes)."""
    worst, missing = 0.0, []
    if state_m is None or state_o is None:
        return math.inf, ["no state"]
    for name in state_o.names():
        if keep is not None and not keep(name):
            continue
        o = state_o.get(name)
        if o is None or (isinstance(o, float) and math.isnan(o)):
            continue
        try:
            m = state_m.get(rename(name, id_map or {}))
        except Exception:  # noqa: BLE001
            missing.append(name)
            continue
        d = abs(m - o) / max(1.0, abs(o)) if math.isfinite(m) else math.inf
        worst = max(worst, d)
    return worst, missing


def m_check(mid: str, ok: Optional[bool], *, entry, state, binding, evidence, value=None, threshold=None,
            detail=None, na_label: Optional[str] = None) -> dict:
    if ok is None:
        return RU.check(mid, "M", "NA", state=state, entry=entry, binding=binding, label=na_label or "NOT_RUN",
                        evidence=evidence, detail=detail)
    return RU.check(mid, "M", "PASS" if ok else "FAIL", state=state, entry=entry, binding=binding, value=value,
                    threshold=threshold, label=None if ok else "NOT_GENERAL", evidence=evidence, detail=detail)
