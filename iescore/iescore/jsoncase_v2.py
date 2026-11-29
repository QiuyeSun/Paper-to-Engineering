"""Generic JSON case format, version 2 (``"format": "iescore-case", "version": 2``): strict, explicit, traceable.

Schema: ``iescore/schema/iescore_case.v2.schema.json`` (JSON Schema 2020-12, shipped with the package; promoted
from the S6 prototype).  The loader here enforces the same rules WITHOUT needing ``jsonschema``; when
``jsonschema`` is importable :func:`validate_schema` runs the schema as a second, independent check.

Rules (differences from version 1, :mod:`iescore.jsoncase`):
  * every object is closed: an unknown key is a load error naming its path (no silent drops).  Keys that
    start with 'x-' are allowed at the top level, in ``meta`` and in node/pipe objects; they are informational:
    top-level and meta 'x-' keys are kept in ``case.meta``, node/pipe 'x-' keys are never read;
  * units are part of the key names (``_MW``, ``_m3h``, ``_kPa``, ``_C``, ``_m``, ``_mm``, ``_W_m2K``, ``_W_mK``,
    ``_mK_W``, ``_kg_m3``, ``_kJ_kgK``, ``_m2_s``, ``_K``, ``_Pa_s2_per_kg2`` = Pa per (kg/s)^2);
  * no silent physical defaults: every network states its temperatures, densities, heat capacity, roughness
    and friction law (version 1 silently fills in IES134 constants);
  * the heat/cold ``model`` block carries the equations a benchmark answer depends on: ``friction``
    ('shifrinson' | 'colebrook' | 'swamee_jain' | 'fixed_K'), ``nu_m2_s`` (Re-dependent laws only),
    ``alpha`` (multiplies K for every law except 'fixed_K', where a per-pipe ``K_Pa_s2_per_kg2`` is the
    complete resistance and alpha must be absent or 0), ``rough_mm`` (or per pipe), ``slack_mode``
    ('pin' default | 'mix'), ``laminar_transition`` (optional assertion of the one rule iescore implements,
    :data:`LAMINAR_TRANSITION`);
  * heat loss per pipe: exactly one of ``U_W_m2K`` (per surface area, iescore native), ``lambda_W_mK`` (per
    metre, U = lambda / (pi D)) or ``R_mK_W`` (lambda = 1/R);
  * node ``type`` (optional) is cross-checked against the sign of phi (heat/cold: load > 0, source < 0) or of
    load - supply (gas), and against the slack;
  * fields iescore cannot solve yet are part of the vocabulary so that a converter can carry them, and the
    loader REFUSES a case that uses them (NotImplementedError naming the field): per-node ``Ts_set_C`` /
    ``To_C`` and per-pipe ``Ta_C`` that differ from the network value, ``in_service: false``, non-empty
    ``pumps`` / ``compressors``, gas ``P_set_kPa``, per-pipe gas roughness that differs between pipes, and the
    reserved device lists ``chp_heat_slack``, ``chp_electric_slack``, ``heat_pump``, ``circulation_pump``;
  * profile conventions stay solve-time choices, as in version 1: gas Reynolds convention, pressure basis
    and friction (Profile.gas_re / gas_pressure / gas_friction / P_atm), heat/cold load_return, mass factor
    and sink-slack Tr.  They are not network keys (the profile sets them), but a case STATES the ones its
    answers depend on in ``meta.profile_requirements`` (closed object, every key optional: thermal_mass_factor,
    load_return, sink_slack_Tr_C, gas_re_convention, gas_pressure_basis, gas_friction, P_atm_kPa; the value
    'any' = the answers do not depend on it; :func:`iescore.profiles.requirement_problems`).  It is kept in
    ``case.meta['profile_requirements']`` (so it is written back, appears in summary['case'] and survives a
    version-1 export), never enters the fingerprint, and :func:`iescore.system.solve_system` refuses a profile
    that contradicts it (ProfileRequirementError) unless SolveOptions(profile_requirements='flag').  A case of
    ``meta.status`` 'external-benchmark' must carry the block with every key of its carriers (heat/cold:
    thermal_mass_factor, load_return, sink_slack_Tr_C; gas: gas_re_convention, gas_pressure_basis,
    gas_friction, and P_atm_kPa when the basis is 'absolute'), so a benchmark gate never depends on an
    unrecorded default profile;
  * ``meta``: description, status, source (benchmark, citation, url, license, commit, files and converter
    with sha256, the list of conversions applied), profile_requirements, the identity keys of version 1
    (base_identity, base_fingerprint, input_rows, unregistered_name) and ``extra`` (free-form, merged into
    ``case.meta``; the version-1 meta keys of an exported IES134 case go there);
  * ``expected`` (optional): published or reference answers of a benchmark, for comparison only; the solver
    never reads them.  They are kept in memory as ``case.meta['_expected']`` (never exported or summarised)
    and compared with :func:`compare_expected`, which records the profile of the result and any conflict with
    ``meta.profile_requirements``.  ``tol_abs`` (optional) is a finite number >= 0, ``printed_digits`` an
    integer >= 0 (as in the schema).

Identity: the case content maps onto the same in-memory model as version 1, and the new model fields enter
the fingerprint only when they differ from the default (iescore.identity), so a version-1 case converted with
:func:`convert_v1` has the same fingerprint and the same solution, bit for bit.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np

from .electric import ElectricNet
from .gas import GasNet
from .profiles import (GAS_REQUIREMENTS, REQUIREMENTS, THERMAL_REQUIREMENTS, ProfileRequirementError,
                       profile_conflicts, requirement_problems)
from .system import CCHP, EB, EC, GB, P2G, TS, Control, Devices, MultiEnergyCase
from .thermal import ThermalNet

FORMAT = "iescore-case"
VERSION = 2
SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "iescore_case.v2.schema.json"
LAMINAR_TRANSITION = "laminar_64_Re_le_2300_linear_to_4000"
FRICTION_LAWS = ("shifrinson", "colebrook", "swamee_jain", "fixed_K")
STATUS = ("external-benchmark", "derived", "illustrative", "legacy-export")
EVIDENCE = ("published-table", "published-code-output", "our-run-of-other-code")
_DEV = {"cchp": CCHP, "p2g": P2G, "eb": EB, "gb": GB, "ts": TS, "ec": EC}
_RESERVED_DEVICES = ("chp_heat_slack", "chp_electric_slack", "heat_pump", "circulation_pump")
_FREE = "<free>"


def _dev_spec(cls):
    return {"keys": {f.name: None for f in dataclasses.fields(cls)}}


# closed-object vocabulary: keys -> child spec (None: leaf value, _FREE: free-form object, [name]: list of objects)
SPECS = {
    "case": {"keys": {"format": None, "version": None, "name": None, "meta": "meta", "electric": "electric",
                      "gas": "gas", "heat": "thermal", "cold": "thermal", "devices": "devices", "control": "control",
                      "expected": "expected"}, "required": ("format", "version", "name"), "x": True},
    "meta": {"keys": {"description": None, "status": None, "source": "source", "base_identity": None,
                      "base_fingerprint": _FREE, "input_rows": _FREE, "unregistered_name": None, "extra": _FREE,
                      "profile_requirements": "profile_requirements"},
             "x": True},
    "profile_requirements": {"keys": {k: None for k in REQUIREMENTS}},
    "source": {"keys": {"benchmark": None, "citation": None, "url": None, "license": None, "commit": None,
                        "files": ["file_ref"], "converter": "file_ref", "conversions": None}},
    "file_ref": {"keys": {"path": None, "sha256": None, "sheet": None, "rows": None}, "required": ("path", "sha256")},
    "electric": {"keys": {"baseMVA": None, "bus": None, "gen": None, "branch": None, "bus_labels": None,
                          "branch_labels": None, "gen_labels": None}, "required": ("baseMVA", "bus", "gen", "branch")},
    "gas": {"keys": {"slack": None, "P_slack_kPa": None, "model": "gas_model", "nodes": ["gas_node"],
                     "pipes": ["gas_pipe"], "compressors": None},
            "required": ("slack", "P_slack_kPa", "model", "nodes", "pipes")},
    "gas_model": {"keys": {"rho_kg_m3": None, "nu_m2_s": None, "rough_mm": None, "T_K": None, "T0_K": None, "Z": None},
                  "required": ("rho_kg_m3", "nu_m2_s", "rough_mm", "T_K", "T0_K", "Z")},
    "gas_node": {"keys": {"id": None, "type": None, "load_m3h": None, "supply_m3h": None, "P_set_kPa": None},
                 "required": ("id",), "x": True},
    "gas_pipe": {"keys": {"id": None, "from": None, "to": None, "L_m": None, "D_mm": None, "rough_mm": None,
                          "in_service": None}, "required": ("id", "from", "to", "L_m", "D_mm"), "x": True},
    "thermal": {"keys": {"mode": None, "slack": None, "Ts_set_C": None, "To_C": None, "Ta_C": None,
                         "model": "thermal_model", "nodes": ["thermal_node"], "pipes": ["thermal_pipe"], "pumps": None},
                "required": ("mode", "slack", "Ts_set_C", "To_C", "Ta_C", "model", "nodes", "pipes")},
    "thermal_model": {"keys": {"friction": None, "laminar_transition": None, "alpha": None, "nu_m2_s": None,
                               "rho_kg_m3": None, "cp_kJ_kgK": None, "rough_mm": None, "slack_mode": None},
                      "required": ("friction", "rho_kg_m3", "cp_kJ_kgK")},
    "thermal_node": {"keys": {"id": None, "type": None, "phi_MW": None, "Ts_set_C": None, "To_C": None},
                     "required": ("id",), "x": True},
    "thermal_pipe": {"keys": {"id": None, "from": None, "to": None, "L_m": None, "D_mm": None, "U_W_m2K": None,
                              "lambda_W_mK": None, "R_mK_W": None, "rough_mm": None, "K_Pa_s2_per_kg2": None,
                              "Ta_C": None, "in_service": None},
                     "required": ("id", "from", "to", "L_m", "D_mm"), "x": True},
    "devices": {"keys": {**{k: [f"dev_{k}"] for k in _DEV}, **{k: None for k in _RESERVED_DEVICES}}},
    **{f"dev_{k}": _dev_spec(c) for k, c in _DEV.items()},
    "control": {"keys": {f.name: None for f in dataclasses.fields(Control)}},
    "expected": {"keys": {"source": None, "evidence": None, "quantities": ["expected_q"]},
                 "required": ("source", "quantities")},
    "expected_q": {"keys": {"carrier": None, "quantity": None, "id": None, "value": None, "unit": None, "tol_abs": None,
                            "printed_digits": None}, "required": ("carrier", "quantity", "id", "value", "unit")},
}

# quantities understood by compare_expected: (carrier kind, quantity) -> unit
EXPECTED_UNITS = {("thermal", "m"): "kg/s", ("thermal", "Ts"): "degC", ("thermal", "Tr"): "degC",
                  ("thermal", "p"): "Pa", ("thermal", "slack_exact"): "MW", ("thermal", "slack_nodal"): "MW",
                  ("electric", "Vm"): "p.u.", ("electric", "Va"): "deg", ("gas", "P_gauge"): "kPa",
                  ("gas", "f"): "m3/h", ("gas", "slack_supply"): "m3/h"}


class CaseFormatError(ValueError):
    """A version-2 document violates the format (unknown or missing keys, wrong types, inconsistent data)."""


def structure_problems(d) -> list:
    """Every closed-object violation of a version-2 document: unknown keys, missing required keys, objects or
    lists of the wrong container type.  Empty list = structurally valid."""
    out = []

    def walk(obj, spec_name, path):
        spec = SPECS[spec_name]
        if not isinstance(obj, dict):
            out.append(f"{path or '<root>'}: expected an object, got {type(obj).__name__}")
            return
        for k in spec.get("required", ()):
            if k not in obj:
                out.append(f"{path}{k}: required key missing")
        for k, v in obj.items():
            if k not in spec["keys"]:
                if not (spec.get("x") and str(k).startswith("x-")):
                    out.append(f"{path}{k}: unknown key")
                continue
            child = spec["keys"][k]
            if child is None:
                continue
            if child == _FREE:
                if not isinstance(v, dict):
                    out.append(f"{path}{k}: expected an object")
            elif isinstance(child, list):
                if not isinstance(v, list):
                    out.append(f"{path}{k}: expected a list")
                    continue
                for i, it in enumerate(v):
                    walk(it, child[0], f"{path}{k}[{i}].")
            else:
                walk(v, child, f"{path}{k}.")

    walk(d, "case", "")
    return out


def validate_schema(d) -> list:
    """Error messages of the shipped JSON Schema (needs ``jsonschema``; raises ImportError without it)."""
    import jsonschema
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(schema)
    return [f"{'/'.join(str(p) for p in e.absolute_path)}: {e.message}" for e in v.iter_errors(d)]


# ----------------------------------------------------------------------------------- value helpers
def _err(path, msg):
    return CaseFormatError(f"{FORMAT} v2 {path}: {msg}")


def _num(v, path, positive=False, nonneg=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v):
        raise _err(path, f"expected a finite number, got {v!r}")
    if positive and not v > 0:
        raise _err(path, f"must be > 0, got {v!r}")
    if nonneg and v < 0:
        raise _err(path, f"must be >= 0, got {v!r}")
    return float(v)


def _str(v, path):
    if not isinstance(v, str) or not v:
        raise _err(path, f"expected a non-empty string, got {v!r}")
    return v


def _ids(items, path):
    ids = [_str(it["id"], f"{path}[{i}].id") for i, it in enumerate(items)]
    dup = sorted({x for x in ids if ids.count(x) > 1})
    if dup:
        raise _err(path, f"duplicate ids {dup[:10]}")
    return ids


def _ref(r, ids, path):
    if isinstance(r, bool):
        raise _err(path, f"invalid reference {r!r}")
    if isinstance(r, str):
        try:
            return ids.index(r)
        except ValueError:
            raise _err(path, f"unknown id {r!r}") from None
    if isinstance(r, int) and 0 <= r < len(ids):
        return int(r)
    raise _err(path, f"invalid reference {r!r} (an id or a 0-based index < {len(ids)})")


def _same(a, b):
    return float(a) == float(b)


# ----------------------------------------------------------------------------------- carriers
def _electric_from(e: dict) -> ElectricNet:
    _num(e["baseMVA"], "electric.baseMVA", positive=True)
    for k, w in (("bus", 13), ("gen", 10), ("branch", 11)):
        rows = e[k]
        if not isinstance(rows, list) or any(not isinstance(r, list) or len(r) < w for r in rows):
            raise _err(f"electric.{k}", f"expected a list of rows with >= {w} numbers")
    return ElectricNet(float(e["baseMVA"]), e["bus"], e["gen"], e["branch"], bus_labels=list(e.get("bus_labels", [])),
                       branch_labels=list(e.get("branch_labels", [])), gen_labels=list(e.get("gen_labels", [])))


def _gas_from(g: dict) -> GasNet:
    if g.get("compressors"):
        raise NotImplementedError("gas.compressors: compressors are not solvable in iescore (refused, not dropped)")
    nodes, pipes = g["nodes"], g["pipes"]
    ids = _ids(nodes, "gas.nodes")
    slack = _ref(g["slack"], ids, "gas.slack")
    load, supply = [], []
    for i, n in enumerate(nodes):
        p = f"gas.nodes[{i}]"
        if "P_set_kPa" in n:
            raise NotImplementedError(f"{p}.P_set_kPa: pressure-controlled gas nodes are not solvable in iescore (one slack)")
        ld = _num(n.get("load_m3h", 0.0), f"{p}.load_m3h")
        su = _num(n.get("supply_m3h", 0.0), f"{p}.supply_m3h")
        if "type" in n:
            role = "slack" if i == slack else ("load" if ld - su > 0 else "supply" if ld - su < 0 else "junction")
            if n["type"] != role:
                raise _err(f"{p}.type", f"{n['type']!r} disagrees with the data ({role})")
        load.append(ld)
        supply.append(su)
    mdl = g["model"]
    rough = _num(mdl["rough_mm"], "gas.model.rough_mm", nonneg=True)
    fn, tn, L, D = [], [], [], []
    for k, pp in enumerate(pipes):
        p = f"gas.pipes[{k}]"
        if pp.get("in_service", True) is not True:
            raise NotImplementedError(f"{p}.in_service: out-of-service pipes are not supported (remove the pipe)")
        if "rough_mm" in pp and not _same(_num(pp["rough_mm"], f"{p}.rough_mm", nonneg=True), rough):
            raise NotImplementedError(f"{p}.rough_mm: per-pipe gas roughness different from gas.model.rough_mm")
        fn.append(_ref(pp["from"], ids, f"{p}.from"))
        tn.append(_ref(pp["to"], ids, f"{p}.to"))
        L.append(_num(pp["L_m"], f"{p}.L_m", positive=True))
        D.append(_num(pp["D_mm"], f"{p}.D_mm", positive=True))
    return GasNet(load=load, supply=supply, fn=fn, tn=tn, L_m=L, D_mm=D, slack=slack,
                  P_slack=_num(g["P_slack_kPa"], "gas.P_slack_kPa"), rho=_num(mdl["rho_kg_m3"], "gas.model.rho_kg_m3", positive=True),
                  nu=_num(mdl["nu_m2_s"], "gas.model.nu_m2_s", positive=True), rough_mm=rough,
                  T=_num(mdl["T_K"], "gas.model.T_K", positive=True), T0=_num(mdl["T0_K"], "gas.model.T0_K", positive=True),
                  Z=_num(mdl["Z"], "gas.model.Z", positive=True), node_labels=ids, pipe_labels=_ids(pipes, "gas.pipes"))


def _thermal_from(t: dict, key: str) -> ThermalNet:
    if t.get("pumps"):
        raise NotImplementedError(f"{key}.pumps: pumps are not solvable in iescore (refused, not dropped)")
    mode = t["mode"]
    if mode not in ("heat", "cool"):
        raise _err(f"{key}.mode", f"must be 'heat' or 'cool', got {mode!r}")
    mdl = t["model"]
    fric = mdl["friction"]
    if fric not in FRICTION_LAWS:
        raise _err(f"{key}.model.friction", f"must be one of {FRICTION_LAWS}, got {fric!r}")
    flow_law = fric in ("colebrook", "swamee_jain")
    if "laminar_transition" in mdl:
        if not flow_law:
            raise _err(f"{key}.model.laminar_transition", "applies only to the Reynolds-dependent laws")
        if mdl["laminar_transition"] != LAMINAR_TRANSITION:
            raise NotImplementedError(f"{key}.model.laminar_transition: only {LAMINAR_TRANSITION!r} is implemented")
    if flow_law and "nu_m2_s" not in mdl:
        raise _err(f"{key}.model.nu_m2_s", f"required by friction {fric!r}")
    if not flow_law and "nu_m2_s" in mdl:
        raise _err(f"{key}.model.nu_m2_s", f"not used by friction {fric!r} (remove it, or use an 'x-' key)")
    if fric == "fixed_K":
        if "alpha" in mdl and _num(mdl["alpha"], f"{key}.model.alpha", nonneg=True) != 0.0:
            raise _err(f"{key}.model.alpha", "'fixed_K' takes the complete K per pipe: alpha is not applied (fold local "
                       "losses into K_Pa_s2_per_kg2)")
        alpha = 0.0
    else:
        if "alpha" not in mdl:
            raise _err(f"{key}.model.alpha", f"required by friction {fric!r} (multiplies K by 1 + alpha)")
        alpha = _num(mdl["alpha"], f"{key}.model.alpha", nonneg=True)
    slack_mode = mdl.get("slack_mode", "pin")
    if slack_mode not in ("pin", "mix"):
        raise _err(f"{key}.model.slack_mode", f"must be 'pin' or 'mix', got {slack_mode!r}")
    Ts_set = _num(t["Ts_set_C"], f"{key}.Ts_set_C")
    To = _num(t["To_C"], f"{key}.To_C")
    Ta = _num(t["Ta_C"], f"{key}.Ta_C")
    nodes, pipes = t["nodes"], t["pipes"]
    ids = _ids(nodes, f"{key}.nodes")
    slack = _ref(t["slack"], ids, f"{key}.slack")
    phi = np.zeros(len(ids))
    for i, n in enumerate(nodes):
        p = f"{key}.nodes[{i}]"
        for k_, net_v in (("Ts_set_C", Ts_set), ("To_C", To)):
            if k_ in n and not _same(_num(n[k_], f"{p}.{k_}"), net_v):
                raise NotImplementedError(f"{p}.{k_}: a per-node value different from {key}.{k_} is not solvable in iescore")
        phi[i] = _num(n.get("phi_MW", 0.0), f"{p}.phi_MW")
        if "type" in n:
            role = "slack" if i == slack else ("load" if phi[i] > 0 else "source" if phi[i] < 0 else "junction")
            if n["type"] != role:
                raise _err(f"{p}.type", f"{n['type']!r} disagrees with the sign of phi_MW ({role})")
    phi[slack] = 0.0
    if fric == "fixed_K" and ("rough_mm" in mdl or any("rough_mm" in pp for pp in pipes)):
        raise _err(f"{key}.model.rough_mm", "not used by friction 'fixed_K' (remove it, or use an 'x-' key)")
    rough_net = _num(mdl["rough_mm"], f"{key}.model.rough_mm", nonneg=True) if "rough_mm" in mdl else None
    fn, tn, L, Dmm, U, rough, Kf = [], [], [], [], [], [], []
    for k, pp in enumerate(pipes):
        p = f"{key}.pipes[{k}]"
        if pp.get("in_service", True) is not True:
            raise NotImplementedError(f"{p}.in_service: out-of-service pipes are not supported (remove the pipe)")
        if "Ta_C" in pp and not _same(_num(pp["Ta_C"], f"{p}.Ta_C"), Ta):
            raise NotImplementedError(f"{p}.Ta_C: a per-pipe ambient temperature different from {key}.Ta_C is not solvable")
        fn.append(_ref(pp["from"], ids, f"{p}.from"))
        tn.append(_ref(pp["to"], ids, f"{p}.to"))
        L.append(_num(pp["L_m"], f"{p}.L_m", positive=True))
        D = _num(pp["D_mm"], f"{p}.D_mm", positive=True)
        Dmm.append(D)
        heat = [h for h in ("U_W_m2K", "lambda_W_mK", "R_mK_W") if h in pp]
        if len(heat) != 1:
            raise _err(p, f"exactly one of U_W_m2K, lambda_W_mK, R_mK_W is required, got {heat}")
        if heat[0] == "U_W_m2K":
            U.append(_num(pp["U_W_m2K"], f"{p}.U_W_m2K", nonneg=True))
        elif heat[0] == "lambda_W_mK":
            U.append(_num(pp["lambda_W_mK"], f"{p}.lambda_W_mK", nonneg=True) / (np.pi * D / 1000.0))
        else:
            U.append((1.0 / _num(pp["R_mK_W"], f"{p}.R_mK_W", positive=True)) / (np.pi * D / 1000.0))
        if "rough_mm" in pp:
            rough.append(_num(pp["rough_mm"], f"{p}.rough_mm", nonneg=True))
        elif rough_net is not None:
            rough.append(rough_net)
        elif fric != "fixed_K":
            raise _err(f"{p}.rough_mm", f"roughness required by friction {fric!r} (per pipe or {key}.model.rough_mm)")
        if "K_Pa_s2_per_kg2" in pp:
            if fric != "fixed_K":
                raise _err(f"{p}.K_Pa_s2_per_kg2", "a given K is used only with friction 'fixed_K'")
            Kf.append(_num(pp["K_Pa_s2_per_kg2"], f"{p}.K_Pa_s2_per_kg2", nonneg=True))
        elif fric == "fixed_K":
            raise _err(f"{p}.K_Pa_s2_per_kg2", "required by friction 'fixed_K'")
    if rough and len(set(rough)) == 1:
        rough_mm = rough[0]
    elif rough:
        rough_mm = np.asarray(rough, float)
    else:
        rough_mm = rough_net if rough_net is not None else 0.0
    kw = dict(fn=fn, tn=tn, L_m=L, D_mm=Dmm, U=U, slack=slack, phi=phi, Ts_set=Ts_set, To=To, Ta=Ta,
              cp=_num(mdl["cp_kJ_kgK"], f"{key}.model.cp_kJ_kgK", positive=True),
              rho=_num(mdl["rho_kg_m3"], f"{key}.model.rho_kg_m3", positive=True), rough_mm=rough_mm, alpha=alpha,
              mode=mode, node_labels=ids, pipe_labels=_ids(pipes, f"{key}.pipes"), friction=fric, slack_mode=slack_mode)
    if flow_law:
        kw["nu"] = _num(mdl["nu_m2_s"], f"{key}.model.nu_m2_s", positive=True)
    if fric == "fixed_K":
        kw["K_fixed"] = np.asarray(Kf, float)
    return ThermalNet(**kw)


def _devices_from(dv: dict, gl, hl, cl) -> Devices:
    for k in _RESERVED_DEVICES:
        if dv.get(k):
            raise NotImplementedError(f"devices.{k}: not solvable in iescore (reserved; refused, not dropped)")
    refs = {"cchp": {"gas_node": gl, "heat_node": hl}, "p2g": {"gas_node": gl}, "eb": {"heat_node": hl},
            "gb": {"heat_node": hl, "gas_node": gl}, "ts": {"heat_node": hl}, "ec": {"cold_node": cl}}
    out = {}
    for name, cls in _DEV.items():
        items = []
        for i, it in enumerate(dv.get(name) or []):
            kw = {k: (float(v) if isinstance(v, str) and v in ("inf", "-inf") else v) for k, v in it.items()}
            for key, labels in refs[name].items():
                if kw.get(key) is not None:
                    kw[key] = _ref(kw[key], labels, f"devices.{name}[{i}].{key}")
            try:
                items.append(cls(**kw))
            except TypeError as exc:
                raise _err(f"devices.{name}[{i}]", str(exc)) from None
        out[name] = items
    return Devices(**out)


def case_from_dict_v2(d: dict) -> MultiEnergyCase:
    """Build a case from a version-2 document (see the module docstring); raises :class:`CaseFormatError`
    (a ValueError) for format violations and NotImplementedError for features iescore cannot solve."""
    if not isinstance(d, dict) or d.get("format") != FORMAT:
        raise CaseFormatError(f"not an {FORMAT} document")
    if d.get("version") != VERSION or isinstance(d.get("version"), bool):
        raise CaseFormatError(f"{FORMAT}: expected version {VERSION}, got {d.get('version')!r}")
    probs = structure_problems(d)
    if probs:
        more = f" ... ({len(probs) - 30} more)" if len(probs) > 30 else ""
        raise CaseFormatError(f"{FORMAT} v2: {len(probs)} problem(s): " + "; ".join(probs[:30]) + more)
    enet = _electric_from(d["electric"]) if d.get("electric") else None
    gnet = _gas_from(d["gas"]) if d.get("gas") else None
    hnet = _thermal_from(d["heat"], "heat") if d.get("heat") else None
    cnet = _thermal_from(d["cold"], "cold") if d.get("cold") else None
    if hnet is not None and hnet.mode != "heat":
        raise _err("heat.mode", "the heat network must have mode 'heat'")
    if cnet is not None and cnet.mode != "cool":
        raise _err("cold.mode", "the cold network must have mode 'cool'")
    dev = _devices_from(d.get("devices") or {}, gnet.node_labels if gnet else [], hnet.node_labels if hnet else [],
                        cnet.node_labels if cnet else [])
    ctrl = Control(**(d.get("control") or {}))
    m = dict(d.get("meta") or {})
    meta = dict(m.pop("extra", {}) or {})
    if "profile_requirements" in meta:               # only the validated meta.profile_requirements block counts
        raise _err("meta.extra.profile_requirements", "profile requirements belong in meta.profile_requirements")
    if "status" in m and m["status"] not in STATUS:
        raise _err("meta.status", f"must be one of {STATUS}")
    _check_profile_requirements(m, gnet, hnet, cnet)
    if "profile_requirements" in m:
        m["profile_requirements"] = dict(m["profile_requirements"])
    meta.update(m)
    meta.update({k: v for k, v in d.items() if str(k).startswith("x-")})
    meta = {k: v for k, v in meta.items() if not str(k).startswith("_")}
    meta.pop("identity", None)                       # never trust a stored identity label (as version 1)
    meta.pop("base_fingerprint_origin", None)
    meta.pop("ignored_keys_v1", None)                # a record of a version-1 load, never taken from a file
    if "base_identity" in meta:
        meta["base_fingerprint_origin"] = "json"
    if d.get("expected"):
        meta["_expected"] = _expected_from(d["expected"])
    return MultiEnergyCase(name=_str(d["name"], "name"), electric=enet, gas=gnet, heat=hnet, cold=cnet, devices=dev,
                           control=ctrl, meta=meta, gen_labels=enet.gen_labels if enet else [])


def _check_profile_requirements(m: dict, gnet, hnet, cnet) -> None:
    """meta.profile_requirements: valid values; complete for the carriers of an 'external-benchmark' case."""
    req = m.get("profile_requirements")
    if req is not None:
        probs = requirement_problems(req)
        if probs:
            raise CaseFormatError(f"{FORMAT} v2: " + "; ".join(probs))
    if m.get("status") != "external-benchmark":
        return
    need = (THERMAL_REQUIREMENTS if (hnet is not None or cnet is not None) else ()) + (GAS_REQUIREMENTS if gnet is not None else ())
    if gnet is not None and isinstance(req, dict) and req.get("gas_pressure_basis") == "absolute":
        need += ("P_atm_kPa",)
    missing = [k for k in need if not (isinstance(req, dict) and k in req)]
    if missing:
        raise _err("meta.profile_requirements", f"an 'external-benchmark' case must state the profile conventions of its "
                   f"answers: missing {missing} (use the value 'any' where the answers do not depend on one)")


def _expected_from(e: dict) -> dict:
    if "evidence" in e and e["evidence"] not in EVIDENCE:
        raise _err("expected.evidence", f"must be one of {EVIDENCE}")
    def is_str(v, path):                          # the schema's {"type": "string"}
        if not isinstance(v, str):
            raise _err(path, f"expected a string, got {v!r}")

    is_str(e["source"], "expected.source")
    qs = []
    for i, q in enumerate(e["quantities"]):
        p = f"expected.quantities[{i}]"
        for k in ("quantity", "id", "unit"):
            is_str(q[k], f"{p}.{k}")
        if q["carrier"] not in ("electric", "gas", "heat", "cold"):
            raise _err(f"{p}.carrier", f"unknown carrier {q['carrier']!r}")
        kind = "thermal" if q["carrier"] in ("heat", "cold") else q["carrier"]
        unit = EXPECTED_UNITS.get((kind, q["quantity"]))
        if unit is not None and q["unit"] != unit:
            raise _err(f"{p}.unit", f"{q['carrier']} {q['quantity']} is in {unit}, got {q['unit']!r}")
        row = {**q, "value": _num(q["value"], f"{p}.value")}
        if "tol_abs" in q:                       # the schema's nonneg: a finite number >= 0 (no NaN, no negative)
            row["tol_abs"] = _num(q["tol_abs"], f"{p}.tol_abs", nonneg=True)
        if "printed_digits" in q:
            v = q["printed_digits"]
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise _err(f"{p}.printed_digits", f"expected an integer >= 0, got {v!r}")
        qs.append(row)
    return {"source": e["source"], "evidence": e.get("evidence"), "quantities": qs}


def load_json_v2(path) -> MultiEnergyCase:
    from .pathutil import public_path
    case = case_from_dict_v2(json.loads(Path(path).read_text(encoding="utf-8")))
    case.meta.setdefault("source_json", public_path(path))
    return case


# ----------------------------------------------------------------------------------- writer / converter
_META_KEYS = ("description", "status", "source", "profile_requirements", "base_identity", "base_fingerprint", "input_rows",
              "unregistered_name")
# in-memory load records that describe the SOURCE file, not the case: never written (the written file is clean)
_LOAD_RECORDS = ("base_fingerprint_origin", "ignored_keys_v1")


def _ser_devices(items):
    out = []
    for it in items:
        row = dataclasses.asdict(it)
        for k, v in row.items():
            if isinstance(v, float) and not np.isfinite(v):
                row[k] = None if np.isnan(v) else ("inf" if v > 0 else "-inf")
        out.append(row)
    return out


def _thermal_to(t: ThermalNet) -> dict:
    ids = [t.node_labels[i] if i < len(t.node_labels) else f"n{i + 1}" for i in range(t.n)]
    pids = [t.pipe_labels[k] if k < len(t.pipe_labels) else f"pipe{k + 1}" for k in range(t.m)]
    mdl = {"friction": t.friction, "rho_kg_m3": float(t.rho), "cp_kJ_kgK": float(t.cp)}
    if t.friction != "fixed_K":
        mdl["alpha"] = float(t.alpha)
    if t.friction in ("colebrook", "swamee_jain"):
        mdl["nu_m2_s"] = float(t.nu)
        mdl["laminar_transition"] = LAMINAR_TRANSITION
    per_pipe_rough = np.ndim(t.rough_mm) != 0
    if not per_pipe_rough and t.friction != "fixed_K":
        mdl["rough_mm"] = float(t.rough_mm)
    if t.slack_mode != "pin":
        mdl["slack_mode"] = t.slack_mode
    pipes = []
    for k in range(t.m):
        pp = {"id": pids[k], "from": ids[int(t.fn[k])], "to": ids[int(t.tn[k])], "L_m": float(t.L_m[k]),
              "D_mm": float(t.D_mm[k]), "U_W_m2K": float(t.U[k])}
        if per_pipe_rough:
            pp["rough_mm"] = float(np.asarray(t.rough_mm, float)[k])
        if t.friction == "fixed_K":
            pp["K_Pa_s2_per_kg2"] = float(t.K_fixed[k])
        pipes.append(pp)
    return {"mode": t.mode, "slack": ids[int(t.slack)], "Ts_set_C": float(t.Ts_set), "To_C": float(t.To),
            "Ta_C": float(t.Ta), "model": mdl,
            "nodes": [{"id": ids[i], "phi_MW": float(0.0 if i == int(t.slack) else t.phi[i])} for i in range(t.n)],
            "pipes": pipes}


def case_to_dict_v2(case: MultiEnergyCase, expected: dict = None) -> dict:
    """Version-2 document of ``case`` (every physical constant explicit).  Meta keys outside the version-2
    vocabulary go to ``meta.extra``; '_' keys are in-memory only and never written; ``expected`` (or
    ``case.meta['_expected']``) is written as the 'expected' block."""
    meta_in = {k: v for k, v in case.meta.items() if not str(k).startswith("_") and k not in _LOAD_RECORDS
               and isinstance(v, (str, int, float, bool, list, dict, type(None)))}
    meta = {k: meta_in.pop(k) for k in _META_KEYS if k in meta_in}
    for k in [k for k in meta_in if str(k).startswith("x-")]:
        meta[k] = meta_in.pop(k)
    if meta_in:
        meta["extra"] = meta_in
    d = {"format": FORMAT, "version": VERSION, "name": case.name, "meta": meta}
    e = case.electric
    if e is not None:
        d["electric"] = {"baseMVA": e.baseMVA, "bus": e.bus.tolist(), "gen": e.gen.tolist(), "branch": e.branch.tolist(),
                         "bus_labels": list(e.bus_labels), "branch_labels": list(e.branch_labels),
                         "gen_labels": list(e.gen_labels)}
    g = case.gas
    if g is not None:
        gids = [g.node_labels[i] if i < len(g.node_labels) else f"G{i + 1}" for i in range(g.n)]
        d["gas"] = {"slack": gids[int(g.slack)], "P_slack_kPa": float(g.P_slack),
                    "model": {"rho_kg_m3": float(g.rho), "nu_m2_s": float(g.nu), "rough_mm": float(g.rough_mm),
                              "T_K": float(g.T), "T0_K": float(g.T0), "Z": float(g.Z)},
                    "nodes": [{"id": gids[i], "load_m3h": float(g.load[i]), "supply_m3h": float(g.supply[i])}
                              for i in range(g.n)],
                    "pipes": [{"id": (g.pipe_labels[k] if k < len(g.pipe_labels) else f"pipe{k + 1}"),
                               "from": gids[int(g.fn[k])], "to": gids[int(g.tn[k])], "L_m": float(g.L_m[k]),
                               "D_mm": float(g.D_mm[k])} for k in range(g.m)]}
    for key, t in (("heat", case.heat), ("cold", case.cold)):
        if t is not None:
            d[key] = _thermal_to(t)
    dv = case.devices
    d["devices"] = {k: _ser_devices(getattr(dv, k)) for k in _DEV}
    d["control"] = dataclasses.asdict(case.control)
    exp = expected if expected is not None else case.meta.get("_expected")
    if exp:
        d["expected"] = {k: v for k, v in exp.items() if v is not None}
    return d


def convert_v1(d1: dict, status: str = None) -> dict:
    """Version-1 document -> version-2 document (through the version-1 loader, so every physical constant the
    version-1 loader fills in by default becomes explicit).  Unknown version-1 keys refuse the conversion."""
    from .jsoncase import case_from_dict
    d2 = case_to_dict_v2(case_from_dict(d1, strict=True))
    if status is not None:
        d2["meta"]["status"] = status
    return d2


# ----------------------------------------------------------------------------------- expected answers
def _value(res, carrier, quantity, ident):
    """Solved value of one expected quantity (None if the quantity is not supported)."""
    if carrier in ("heat", "cold"):
        r = res.heat if carrier == "heat" else res.cold
        net = res.heat_net if carrier == "heat" else res.cold_net
        if r is None:
            raise KeyError(f"no {carrier} network in the result")
        if quantity == "m":
            return float(r.m[net.pipe_labels.index(ident)])
        if quantity in ("Ts", "Tr", "p"):
            return float(getattr(r, quantity)[net.node_labels.index(ident)])
        if quantity in ("slack_exact", "slack_nodal"):
            return float(getattr(r, quantity))
        return None
    if carrier == "electric" and res.electric is not None:
        i = res.electric_net.bus_labels.index(ident)
        if quantity == "Vm":
            return float(res.electric.Vm[i])
        if quantity == "Va":
            return float(res.electric.Va_deg[i])
        return None
    if carrier == "gas" and res.gas is not None:
        if quantity == "P_gauge":
            return float(res.gas.P_gauge[res.gas_net.node_labels.index(ident)])
        if quantity == "f":
            return float(res.gas.f[res.gas_net.pipe_labels.index(ident)])
        if quantity == "slack_supply":
            return float(res.gas.slack_supply)
        return None
    return None


def compare_expected(res, expected: dict = None) -> dict:
    """Compare a SystemResult with an 'expected' block (default: ``res.case.meta['_expected']``).

    Returns {'n', 'n_compared', 'unsupported' (entries whose quantity this function does not know),
    'max_abs' {(carrier/quantity): max |solved - expected|}, 'worst' {(carrier/quantity): id of the max},
    'within_tol' (all entries with a ``tol_abs`` are within it; None if no entry has one; always False when the
    profile contradicts the case's requirements), 'profile' (``res.profile.to_dict()``: the conventions the
    result was solved with), 'profile_requirements' (``case.meta['profile_requirements']`` or None: nothing
    stated), 'profile_mismatch' (the conflicts between the two, re-checked here; [] = consistent)}.  A result
    solved under a contradicting profile (possible only with SolveOptions(profile_requirements='flag')) is
    therefore never reported within tolerance."""
    exp = expected if expected is not None else (res.case.meta or {}).get("_expected")
    if not exp:
        raise ValueError("no expected answers (case.meta['_expected'] is empty)")
    req = (res.case.meta or {}).get("profile_requirements") or None
    try:
        mismatch = profile_conflicts(req, res.profile, (("heat", res.case.heat), ("cold", res.case.cold))) if req else []
    except ProfileRequirementError as exc:
        mismatch = [str(exc)]
    max_abs, worst, unsupported, tol_ok = {}, {}, [], []
    n_cmp = 0
    for q in exp["quantities"]:
        v = _value(res, q["carrier"], q["quantity"], q["id"])
        if v is None:
            unsupported.append(f"{q['carrier']}/{q['quantity']}/{q['id']}")
            continue
        n_cmp += 1
        key = f"{q['carrier']}/{q['quantity']}"
        dlt = abs(v - q["value"])
        if not np.isfinite(dlt):
            dlt = float("inf")
        if dlt > max_abs.get(key, -1.0):
            max_abs[key], worst[key] = dlt, q["id"]
        if q.get("tol_abs") is not None:
            tol_ok.append(dlt <= q["tol_abs"])
    within = all(tol_ok) if tol_ok else None
    if mismatch:
        within = False
    return {"n": len(exp["quantities"]), "n_compared": n_cmp, "unsupported": unsupported, "max_abs": max_abs,
            "worst": worst, "within_tol": within, "profile": res.profile.to_dict(),
            "profile_requirements": dict(req) if req else None, "profile_mismatch": mismatch}
