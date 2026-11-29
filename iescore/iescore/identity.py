"""Case identity: a case keeps the identity of its base case only while its content equals that base.

Project rule: never change a GIVEN power (or set point, control mode, topology, data row) and keep the
same case identity.  The identity is therefore computed from the case content, at solve time, never taken
from a stored label:

  * ``case_fingerprint(case)`` hashes every input that defines the operating point, per component:
    electric bus/gen/branch tables and baseMVA, gas node loads/supplies, pipes and parameters, heat and
    cold net demands, pipes and parameters, every device list, and the control mode.  Labels, names and
    the model profile (Reynolds convention, 0.278 factor, load-return rule, ...) are not part of the case.
    The opt-in heat/cold model fields (friction law with nu or K_fixed, slack_mode) are case data and are
    hashed as the components ``<carrier>.model`` / ``<carrier>.K_fixed`` only when they differ from the
    default model, so the fingerprints of default cases do not change.
  * A builder that creates a registered case stores ``meta['base_identity']`` and ``meta['base_fingerprint']``
    (the fingerprint of the base case, built from the legacy files).  The IES134 builder chooses the base from
    the CONTENT of the input rows (``iescore.ies134._assign_base``): 'legacy/asis/abcK' only for rows equal to the
    as-received row K, ``derived/legacy-inject/<ts>/<wtpv>/<q>@<12-hex digest of the rows>`` for dataset rows,
    and no base ('unregistered/IES134-arrays+<hash>') for bare arrays.
  * ``case_identity(case)`` returns the base identity if every component equals the base fingerprint, and
    ``derived/<base>+<hash of the changed components>`` otherwise (a leading 'derived/' of the base is not
    repeated), with the list of changed components.  A case without a base is ``unregistered/<name>+<hash>``.
  * Cases read from JSON are not trusted blindly: the base fingerprint of a registered IES134 base is rebuilt
    from the legacy Demo files ('legacy/asis/abcK' from row K; 'derived/legacy-inject/...@<sha>' from the rows
    stored in the file, which must reproduce the digest).  A stored fingerprint that disagrees makes the case
    derived (``base_fingerprint_mismatch``).  Where the base cannot be rebuilt (legacy files absent, or a base
    family without a rebuild rule) ``base_verified`` is None and the result label says '(unverified)'.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json

import numpy as np

HASH_LEN = 12


def _h_arrays(*arrays) -> str:
    h = hashlib.sha256()
    for a in arrays:
        a = np.asarray(a, dtype=np.float64)
        a = np.where(np.isnan(a), np.nan, a) + 0.0          # one NaN pattern, -0.0 -> 0.0
        h.update(str(a.shape).encode())
        h.update(np.ascontiguousarray(a).astype("<f8").tobytes())
    return h.hexdigest()


def _canon(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float, np.integer, np.floating)):
        x = float(v)
        if np.isnan(x):
            return "nan"
        if np.isinf(x):
            return "inf" if x > 0 else "-inf"
        return repr(x + 0.0)
    if isinstance(v, (list, tuple, np.ndarray)):
        return [_canon(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _canon(x) for k, x in v.items()}
    return str(v)


def _h_obj(obj) -> str:
    return hashlib.sha256(json.dumps(_canon(obj), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def case_fingerprint(case) -> dict:
    """Per-component sha256 of the case content (see module docstring)."""
    fp = {}
    e = case.electric
    if e is not None:
        fp["electric.baseMVA"] = _h_arrays([e.baseMVA])
        fp["electric.bus"] = _h_arrays(e.bus)
        fp["electric.gen"] = _h_arrays(e.gen)
        fp["electric.branch"] = _h_arrays(e.branch)
    g = case.gas
    if g is not None:
        fp["gas.nodes"] = _h_arrays(g.load, g.supply)
        fp["gas.pipes"] = _h_arrays(g.fn, g.tn, g.L_m, g.D_mm)
        fp["gas.params"] = _h_arrays([g.slack, g.P_slack, g.rho, g.nu, g.rough_mm, g.T, g.T0, g.Z])
    for key, t in (("heat", case.heat), ("cold", case.cold)):
        if t is None:
            continue
        phi = np.asarray(t.phi, float).copy()
        phi[int(t.slack)] = 0.0                                   # the slack entry is ignored by the model
        fp[f"{key}.phi"] = _h_arrays(phi)
        fp[f"{key}.pipes"] = _h_arrays(t.fn, t.tn, t.L_m, t.D_mm, t.U)
        friction = getattr(t, "friction", "shifrinson")
        if friction == "fixed_K":                   # roughness and alpha do not enter a given K: not hashed
            fp[f"{key}.params"] = _h_obj([int(t.slack), t.Ts_set, t.To, t.Ta, t.cp, t.rho, None, None, t.mode])
        else:
            fp[f"{key}.params"] = _h_obj([int(t.slack), t.Ts_set, t.To, t.Ta, t.cp, t.rho, t.rough_mm, t.alpha, t.mode])
        # opt-in model fields (S6): hashed only when they differ from the default model, so every fingerprint of a
        # default case (IES134 exports, version-1 JSON) is unchanged
        model = {}
        if friction != "shifrinson":
            model["friction"] = friction
        if friction in ("colebrook", "swamee_jain"):
            model["nu"] = t.nu
        if getattr(t, "slack_mode", "pin") != "pin":
            model["slack_mode"] = t.slack_mode
        if model:
            fp[f"{key}.model"] = _h_obj(model)
        if friction == "fixed_K":
            fp[f"{key}.K_fixed"] = _h_arrays(t.K_fixed)
    dv = case.devices
    for name in ("cchp", "p2g", "eb", "gb", "ts", "ec"):
        items = getattr(dv, name)
        rows = []
        for it in items:
            d = dataclasses.asdict(it)
            d.pop("name", None)
            rows.append(d)
        fp[f"devices.{name}"] = _h_obj(rows)
    fp["control"] = _h_obj(dataclasses.asdict(case.control))
    return fp


def _digest(fp: dict, keys=None) -> str:
    keys = sorted(fp) if keys is None else sorted(keys)
    return hashlib.sha256("\n".join(f"{k}={fp.get(k)}" for k in keys).encode()).hexdigest()[:HASH_LEN]


def _rebuild_base_fingerprint(base_id: str, meta: dict):
    """Fingerprint of a registered base rebuilt from the legacy Demo files (None if it cannot be rebuilt)."""
    from . import ies134
    return ies134.rebuild_base_fingerprint(base_id, meta)


def case_identity(case, verify: bool = True) -> dict:
    """Identity of ``case`` from its content (see module docstring).

    Returns {'identity', 'status' ('base'|'derived'|'no_base'), 'base_identity', 'changes', 'fingerprint'
    (short digest of the whole case), 'base_verified' (True: built in this process or rebuilt and equal;
    False: rebuilt and different; None: could not be verified), 'label' (the identity, with ' (unverified)'
    appended when a stored base could not be verified)}."""
    meta = case.meta or {}
    fp = case_fingerprint(case)
    full = _digest(fp)
    base_id = meta.get("base_identity")
    base_fp = meta.get("base_fingerprint")
    out = {"fingerprint": full, "base_identity": base_id, "changes": [], "base_verified": None}
    if not base_id or not isinstance(base_fp, dict):
        out.update(identity=f"unregistered/{meta.get('unregistered_name') or case.name}+{full}", status="no_base")
        out["label"] = out["identity"]
        return out
    verified = None
    if verify and meta.get("base_fingerprint_origin") != "built":
        rebuilt = _rebuild_base_fingerprint(base_id, meta)
        if rebuilt is not None:
            verified = rebuilt == base_fp
            if not verified:
                out["base_fingerprint_mismatch"] = sorted(k for k in set(rebuilt) | set(base_fp)
                                                          if rebuilt.get(k) != base_fp.get(k))
                base_fp = rebuilt
    elif meta.get("base_fingerprint_origin") == "built":
        verified = True
    out["base_verified"] = verified
    changes = sorted(k for k in set(fp) | set(base_fp) if fp.get(k) != base_fp.get(k))
    out["changes"] = changes
    if not changes:
        out.update(identity=base_id, status="base")
    else:
        stem = base_id[len("derived/"):] if base_id.startswith("derived/") else base_id
        out.update(identity=f"derived/{stem}+{_digest(fp, changes)}", status="derived")
    out["label"] = out["identity"] + (" (unverified)" if verified is None else "")
    return out


def set_base(case, base_identity: str, base_case=None) -> None:
    """Record ``base_identity`` and the fingerprint of ``base_case`` (default: ``case`` itself, as built)."""
    case.meta["base_identity"] = base_identity
    case.meta["base_fingerprint"] = case_fingerprint(base_case if base_case is not None else case)
    case.meta["base_fingerprint_origin"] = "built"
