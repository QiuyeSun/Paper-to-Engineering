"""XM.path: a formulation's F is the paper's physics off the root, not only at it (S9 harden round 3, finding SEC-1).

    extra_points(bases, offset, seed_text, n) -> [n, len(x)]       evaluator-chosen probe points
    path_result(F, eq_blocks, regs, tol) -> dict                    per-row fit of the candidate's F on trusted forms
    path_check(result, ...) -> check 'XM.path'

XM (xmodel.py) asks the candidate's F to vanish at the trusted root, J asks its Jacobian to match central differences
of its own F, and F1 / F2 pin the start and replay the registered rule on the candidate's own F / J.  None of these
looks at F away from the root through the physics: a formulation whose residual() privately solves for the root and
returns A (x - x*) (or x - x*) passes all of them and reaches the root in one Newton step, forging the iteration
count a fewer_iterations claim is decided on (review round 2, SEC-1).

XM.path ties every row of F to the trusted physics at points the candidate does not choose: the registered start
X[0], every recorded iterate (their F is in the probe table already) and `n` extra points drawn around the start, the
first iterate and the trusted root (or the final iterate), each component moved by a relative r in [-s, s], s in
(0.1, 0.01, 1e-4) (the smallest scale puts points inside any neighbourhood of a base wider than 1e-4 relative where an
F could differ from the physics), in the canonical basis (pack.canonical_offset: degC temperatures, so a Kelvin or T - Ta formulation gets the same
physical moves).  Draws are integers (bitwise identical points on every host, as metamorphic.perturbed_start), seeded
by the job name and, since round 4 (C2a), HMAC-SHA256 of the run's sealed seeds (seed_text): unpredictable to the
candidate author, identical on a trusted-only re-judge with the same seeds.  A finite recorded iterate or a point of
scale <= 0.01 where F is non-finite (or the probe raised) fails NONFINITE_AT_PROBE (round 4, C2b); a point of scale
0.1 may leave the formulation's domain and is dropped (counted).  At each point the trusted side maps x to a CanonicalState (pack.state_of, the
basis of the candidate's own returned state) and evaluates pack.formulation_rows: per-element residual arrays in the
forms a faithful formulation may write (e.g. Liu: heat power or mass continuity, mixing in MW or K with the inflow or
outflow coefficient, loop rows as any combination of the chord laws).  A row of F passes when, over the points, it is
a constant multiple of one element of one array (relative residual <= XM.path_rel, default 1e-6), or for an array
named 'span:<name>' a constant linear combination of its elements.  Any constant unit factor and sign is absorbed by
the fit, so the declared units, the row order, the loop basis and the temperature basis are free; a surrogate is not
(the golden Liu formulation fits to 1e-15, the affine and identity surrogates of the review to 2e-2 .. 6e-1).
Failure label OFF_ROOT_PHYSICS (leaf XM: validation FAIL_RESIDUAL); NA (PACK_HOOK_MISSING:formulation_rows,
TOO_FEW_POINTS, STATE_UNMAPPABLE) leaves the formulation's F unverified off the root, and the claims that count its
iterations are then INCONCLUSIVE (claims.unusable, results 'physics_pinned').
"""
from __future__ import annotations

import hashlib
import hmac
import math
from typing import Mapping, Optional

import numpy as np

from . import rules as RU

STEPS = 2 ** 20
SCALES = (0.1, 0.01, 1e-4)


def _seed(text: str) -> int:
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")


def seed_text(seeds: Optional[bytes], name: str, purpose: str = "xm.path") -> tuple:
    """(seed text, sealed) of the evaluator's probe points of job `name` (S9 harden round 4, C2a): with the run's
    sealed metamorphic seeds the text carries HMAC-SHA256(seeds, 'ai4r-s9|<purpose>') (never the public seed_sha256),
    so a candidate author who reads this code cannot predict the points, while a trusted-only re-judge holding the same
    seeds rebuilds them bitwise; without seeds the old public text '<purpose>|<name>' (sealed False)."""
    if seeds:
        mat = hmac.new(bytes(seeds), f"ai4r-s9|{purpose}".encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{purpose}|{mat}|{name}", True
    return f"{purpose}|{name}", False


def point_scales(nbases: int, n: int, scales=SCALES) -> np.ndarray:
    """The relative scale of each of the n extra points of extra_points over `nbases` bases."""
    nb = max(1, int(nbases))
    return np.array([float(scales[(i // nb) % len(scales)]) for i in range(int(n))])


def extra_points(bases, offset, seed_text: str, n: int, scales=SCALES) -> np.ndarray:
    """n points cycling over the bases (point i around bases[i % len(bases)]) and, per round over the bases, through
    `scales`; each component c_j = x_j + offset_j (canonical basis) is multiplied by 1 + s k_j / 2^20 with integers
    k_j uniform in [-2^20, 2^20] (seeded by sha256 of seed_text and the point index), then mapped back."""
    bs = [np.asarray(b, dtype=float).reshape(-1) for b in bases if b is not None]
    if not bs:
        raise ValueError("extra_points: no base point")
    size = bs[0].size
    off = np.zeros(size) if offset is None else np.asarray(offset, dtype=float).reshape(-1)
    if off.size != size or any(b.size != size for b in bs):
        raise ValueError("extra_points: bases and offset differ in size")
    out = np.empty((int(n), size))
    for i in range(int(n)):
        base = bs[i % len(bs)]
        s = float(scales[(i // len(bs)) % len(scales)])
        k = np.random.default_rng(_seed(f"{seed_text}|{i}")).integers(-STEPS, STEPS, size=size, endpoint=True)
        r = s * (k.astype(np.float64) / float(STEPS))
        c = base + off
        out[i] = c * (1.0 + r) - off
    return out


def regressors(rows_per_point) -> dict:
    """{name: [P, k]} from a list of pack.formulation_rows dicts (one per kept point): single-element arrays keep the
    elements finite at every point; 'span:' arrays keep their full width (a non-finite entry drops the array)."""
    return regressors_idx(rows_per_point)[0]


def regressors_idx(rows_per_point) -> tuple:
    """(regressors, {name: element indices of the kept columns in the full pack array}) (round 4, J.path: the implied
    trusted Jacobian differentiates the matched element of the full array)."""
    if not rows_per_point:
        return {}, {}
    # 'branch:<form>' arrays (Liu policy 1.1.0) are active-set signatures for J.path, never physics forms
    names = sorted(nm for nm in set.intersection(*[set(r) for r in rows_per_point]) if not nm.startswith("branch:"))
    out, idx = {}, {}
    for nm in names:
        try:
            G = np.array([np.asarray(r[nm], dtype=float).reshape(-1) for r in rows_per_point])
        except ValueError:                       # the array changed length between points
            continue
        if G.ndim != 2 or G.shape[1] == 0:
            continue
        if nm.startswith("span:"):
            if np.all(np.isfinite(G)):
                out[nm], idx[nm] = G, np.arange(G.shape[1])
            continue
        keep = np.all(np.isfinite(G), axis=0) & np.any(G != 0.0, axis=0)
        if keep.any():
            out[nm], idx[nm] = G[:, keep], np.flatnonzero(keep)
    return out, idx


def max_span(regs: Mapping) -> int:
    return max([G.shape[1] for nm, G in regs.items() if nm.startswith("span:")] or [0])


def fit_rows(F, regs: Mapping) -> list:
    """[(relative residual, form)] per row of F [P, m]: the best constant multiple of one element of a single array,
    or the best least-squares combination of a 'span:' array's elements; inf for a row that is zero at every point."""
    return [(md["r"], md["form"]) for md in fit_models(F, regs)]


def fit_models(F, regs: Mapping, idx: Optional[Mapping] = None) -> list:
    """Per row of F [P, m]: {r, form, kind ('single' | 'span' | None), name, elem (index in the full pack array; the
    kept-column index when idx is None), coef (the fitted constant, or the span coefficients)} (fit_rows' fit with
    what J.path differentiates)."""
    F = np.asarray(F, dtype=float)
    out = []
    single = {nm: G for nm, G in regs.items() if not nm.startswith("span:")}
    norms = {nm: np.einsum("pk,pk->k", G, G) for nm, G in single.items()}
    for i in range(F.shape[1]):
        f = F[:, i]
        nf = float(np.linalg.norm(f))
        if not math.isfinite(nf) or nf == 0.0:
            out.append({"r": math.inf, "form": "ZERO_ROW" if nf == 0.0 else "NONFINITE", "kind": None})
            continue
        best = {"r": math.inf, "form": None, "kind": None}
        for nm, G in single.items():
            gg = norms[nm]
            proj = G.T @ f
            res2 = np.maximum(nf * nf - np.where(gg > 0, proj * proj / np.where(gg > 0, gg, 1.0), 0.0), 0.0)
            # recompute the best few exactly (the projection formula loses digits when the fit is near exact)
            for j in np.argsort(res2)[:3]:
                a = proj[j] / gg[j] if gg[j] > 0 else 0.0
                r = float(np.linalg.norm(f - a * G[:, j])) / nf
                if r < best["r"]:
                    el = int(idx[nm][int(j)]) if idx is not None and nm in idx else int(j)
                    best = {"r": r, "form": f"{nm}[{int(j)}]", "kind": "single", "name": nm, "elem": el,
                            "coef": float(a)}
        for nm, G in regs.items():
            if not nm.startswith("span:") or G.shape[1] >= F.shape[0]:
                continue
            c, *_ = np.linalg.lstsq(G, f, rcond=None)
            r = float(np.linalg.norm(f - G @ c)) / nf
            if r < best["r"]:
                best = {"r": r, "form": nm, "kind": "span", "name": nm, "coef": np.asarray(c, dtype=float)}
        out.append(best)
    return out


def path_result(F, eq_blocks, regs: Mapping, tol: float, *, points: int, dropped: int = 0,
                idx: Optional[Mapping] = None) -> dict:
    """{ok, worst, per_block {block: {worst, form, rows}}, forms {form family: rows}, points, dropped}; '_models' (the
    per-row fits J.path differentiates; never written to a check) and 'row_scale' (max |F_i| over the points)."""
    models = fit_models(F, regs, idx)
    fits = [(md["r"], md["form"]) for md in models]
    per, forms = {}, {}
    worst = 0.0
    for b in eq_blocks.blocks:
        sl = eq_blocks.slice(b.name)
        blk = fits[sl.start:sl.stop]
        wb, wf = 0.0, None
        for r, form in blk:
            fam = (form or "none").split("[", 1)[0]
            forms[fam] = forms.get(fam, 0) + 1
            if not r <= wb:
                wb, wf = r, form
        per[b.name] = {"worst": wb if math.isfinite(wb) else "inf", "form": wf, "rows": len(blk), "unit": b.unit}
        worst = max(worst, wb)
    ok = bool(per) and worst <= tol
    Fa = np.asarray(F, dtype=float)
    with np.errstate(invalid="ignore"):
        scale = np.max(np.abs(Fa), axis=0) if Fa.size else np.zeros(Fa.shape[1] if Fa.ndim == 2 else 0)
    return {"ok": ok, "worst": worst, "per_block": per, "forms": dict(sorted(forms.items())), "points": int(points),
            "dropped": int(dropped), "threshold": tol, "_models": models, "_row_scale": scale}


def path_check(res: Optional[Mapping], *, entry, state, binding, evidence, error: Optional[str] = None,
               na_label: Optional[str] = None, detail: Optional[Mapping] = None) -> dict:
    if res is None:
        return RU.check("XM.path", "XM", "FAIL" if error else "NA", state=state, entry=entry, binding=binding,
                        label=error or na_label or "NOT_RUN", evidence=evidence, detail=dict(detail or {}))
    bad = sorted((b for b, v in res["per_block"].items()
                  if not (isinstance(v["worst"], float) and v["worst"] <= res["threshold"])),
                 key=lambda b: str(b))
    value = res["worst"] if math.isfinite(res["worst"]) else math.inf
    d = {k: v for k, v in res.items() if not k.startswith("_")}
    d.update(detail or {})
    chk = RU.check("XM.path", "XM", "PASS" if res["ok"] else "FAIL", state=state, entry=entry, binding=binding,
                   value=value, threshold=res["threshold"], label=None if res["ok"] else "OFF_ROOT_PHYSICS",
                   evidence=evidence, detail=d)
    if bad:
        chk["detail"]["failed_blocks"] = bad
    return chk


# ============================================================================================ J.path (round 4, C1)
# J compares the candidate's J with central differences of its OWN F at h = 1e-7, and XM.path verifies F only at
# evaluator points of relative scale >= 1e-4: an F that is the physics at every evaluator point but carries a forged
# local slope inside a smaller ball around the start or an iterate (with a J consistent with that slope) was invisible
# to both.  J.path compares the candidate's J at the start and at every recorded iterate with the Jacobian the
# evaluator derives from TRUSTED code: per row, the fitted XM.path coefficient(s) times the derivative of the matched
# trusted form(s) composed with the trusted state map in the candidate's own layout and basis (central differences of
# pack.formulation_rows o pack.state_of at h_k = J.path_fd_rel max(1, |x_k|)).  A column the trusted state map does not
# move (its name maps to no canonical field) or where the trusted derivative cannot be evaluated is compared with a
# central secant of the candidate's own F at +-d_k (d_k = J.path_secant_rel (1 + u_k / 2) max(1, |x_k|), u_k a sealed
# draw), and those secant points must themselves satisfy the XM.path fit.  Columns J skips (|m| < J_m_skip) and the
# card's declared-neglected blocks stay skipped.  Error per entry |J_ik - Jt_ik| max(1, |x_k|) / S_i with the trusted
# row scale S_i = max_k |Jt_ik| max(1, |x_k|) (unit and sign of the row are free, as in XM.path); FAIL label
# TRUSTED_JACOBIAN_MISMATCH (leaf J: validation FAIL_RESIDUAL, decision D5).


def state_key(state) -> str:
    """A comparable digest of a CanonicalState (a column the trusted map ignores leaves it unchanged)."""
    import json
    try:
        doc = state.to_json()
    except Exception:  # noqa: BLE001 - an unserialisable state never compares equal
        return repr(id(state))
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def model_value(md: Mapping, rows: Mapping) -> float:
    """The fitted trusted value of one row (coef times the matched element, or coef . span) at a point's rows."""
    if md.get("kind") == "single":
        return float(md["coef"]) * float(np.asarray(rows[md["name"]], dtype=float).reshape(-1)[int(md["elem"])])
    if md.get("kind") == "span":
        return float(np.asarray(md["coef"], dtype=float) @ np.asarray(rows[md["name"]], dtype=float).reshape(-1))
    return math.nan


BOUNDARY_HALVINGS = 3


def _sig(md: Mapping, rows: Mapping):
    """The active-set signature of the trusted element a fitted row matches ('branch:<form>' of the pack; Liu policy
    1.1.0), or None when the pack gives none."""
    if md.get("kind") != "single":
        return None
    b = rows.get(f"branch:{md['name']}")
    if b is None:
        return None
    return float(np.asarray(b, dtype=float).reshape(-1)[int(md["elem"])])


def trusted_jacobian(x, models, state_at, rows_of, *, h_rel: float, skip=(), only=None, unverified=None) -> tuple:
    """(Jt [m, n], unmapped columns, failed columns): the implied trusted Jacobian of the fitted rows at x.  state_at(x)
    -> CanonicalState (trusted map in the candidate's layout and basis); rows_of(state) -> pack.formulation_rows.
    only: the columns to compute (the others stay 0).
    Boundary rule (Liu policy 1.1.0, T2 v4 Sec. 4): when the pack gives 'branch:<form>' signatures and a matched
    element's signature differs between x, x + h and x - h (the stencil crosses a piecewise boundary), h is halved up
    to BOUNDARY_HALVINGS times; entries still crossing are appended to `unverified` as (row, column) and must not be
    counted as verified by the caller."""
    x = np.asarray(x, dtype=float).reshape(-1)
    n, m = x.size, len(models)
    Jt = np.zeros((m, n))
    unmapped, failed = [], []
    s0 = state_at(x)
    k0 = state_key(s0)
    r0 = None
    if any(md.get("kind") == "single" for md in models):
        try:
            r0 = rows_of(s0)
        except Exception:  # noqa: BLE001 - no base rows: no signature comparison
            r0 = None
    sig0 = [(_sig(md, r0) if r0 is not None else None) for md in models]
    use_sig = any(sg is not None for sg in sig0)
    skip = set(int(k) for k in skip)
    only = None if only is None else set(int(k) for k in only)
    for k in range(n):
        if k in skip or (only is not None and k not in only):
            continue
        h = float(h_rel) * max(1.0, abs(float(x[k])))
        try:
            for attempt in range(BOUNDARY_HALVINGS + 1):
                xp, xm = x.copy(), x.copy()
                xp[k] += h
                xm[k] -= h
                sp, sm = state_at(xp), state_at(xm)
                if state_key(sp) == k0 and state_key(sm) == k0:
                    break
                rp, rm = rows_of(sp), rows_of(sm)
                cross = [i for i, md in enumerate(models) if use_sig and sig0[i] is not None
                         and not (_sig(md, rp) == sig0[i] and _sig(md, rm) == sig0[i])]
                if not cross or attempt == BOUNDARY_HALVINGS:
                    break
                h /= 2.0
            if state_key(sp) == k0 and state_key(sm) == k0:
                unmapped.append(k)
                continue
            col = np.array([(model_value(md, rp) - model_value(md, rm)) / (2.0 * h) for md in models])
            if use_sig and cross:
                if unverified is not None:
                    unverified.extend((int(i), int(k)) for i in cross)
                col[np.asarray(cross, dtype=int)] = 0.0
        except Exception:  # noqa: BLE001 - the trusted derivative is not available in this column: secant
            failed.append(k)
            continue
        if not np.all(np.isfinite(col)):
            failed.append(k)
            continue
        Jt[:, k] = col
    return Jt, unmapped, failed


def secant_steps(x, cols, seed_text_: str, rel: float) -> np.ndarray:
    """d_k = rel (1 + u_k / 2) max(1, |x_k|) for the listed columns (u_k in [0, 1], integer draws seeded by the sealed
    text): the secant points cannot be predicted from this code."""
    x = np.asarray(x, dtype=float).reshape(-1)
    k = np.random.default_rng(_seed(seed_text_)).integers(0, STEPS, size=max(1, len(cols)), endpoint=True)
    u = k.astype(np.float64) / float(STEPS)
    return np.array([float(rel) * (1.0 + 0.5 * u[i]) * max(1.0, abs(float(x[c]))) for i, c in enumerate(cols)])


def jpath_compare(Jc, Jt, x, mask) -> dict:
    """{max_rel_error, worst {row, col}, rows_compared, cols_compared} of the candidate's J against the trusted one."""
    Jc = np.asarray(Jc, dtype=float)
    Jt = np.asarray(Jt, dtype=float)
    x = np.asarray(x, dtype=float).reshape(-1)
    mask = np.asarray(mask, dtype=bool)
    if Jc.shape != Jt.shape:
        return {"max_rel_error": math.inf, "worst": None, "label": "SHAPE"}
    if not np.all(np.isfinite(Jc[mask])):
        return {"max_rel_error": math.inf, "worst": None, "label": "NONFINITE"}
    xs = np.maximum(1.0, np.abs(x))[None, :]
    S = np.max(np.where(mask, np.abs(Jt) * xs, 0.0), axis=1) if Jt.size else np.zeros(Jt.shape[0])
    D = np.where(mask, np.abs(Jc - Jt) * xs, 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        err = np.where(S[:, None] > 0, D / np.where(S[:, None] > 0, S[:, None], 1.0), np.where(D > 0, math.inf, 0.0))
    worst = float(np.max(err)) if err.size else 0.0
    i, j = (np.unravel_index(int(np.argmax(err)), err.shape) if err.size else (0, 0))
    return {"max_rel_error": worst, "worst": {"row": int(i), "col": int(j)} if err.size else None,
            "rows_compared": int(np.count_nonzero(mask.any(axis=1))),
            "cols_compared": int(np.count_nonzero(mask.any(axis=0))),
            "_col_err": np.max(err, axis=0) if err.size else np.zeros(0)}


def jpath_check(bases: Optional[Mapping], *, tol: float, entry, state, binding, evidence, error: Optional[str] = None,
                na_label: Optional[str] = None, detail: Optional[Mapping] = None) -> dict:
    """Check 'J.path' (leaf J) over the per-base comparisons {base: jpath_compare result (+ names)}."""
    if not bases:
        return RU.check("J.path", "J", "FAIL" if error else "NA", state=state, entry=entry, binding=binding,
                        label=error or na_label or "NOT_RUN", evidence=evidence, detail=dict(detail or {}))
    worst = max(float(r.get("max_rel_error", math.inf)) for r in bases.values())
    bad = sorted(b for b, r in bases.items() if not float(r.get("max_rel_error", math.inf)) <= tol)
    d = {"bases": {b: {k: v for k, v in r.items() if not k.startswith("_")} for b, r in bases.items()},
         "failed_bases": bad[:20]}
    d.update(detail or {})
    return RU.check("J.path", "J", "FAIL" if bad else "PASS", state=state, entry=entry, binding=binding,
                    value=worst if math.isfinite(worst) else "inf", threshold=tol,
                    label="TRUSTED_JACOBIAN_MISMATCH" if bad else None, evidence=evidence, detail=d)
