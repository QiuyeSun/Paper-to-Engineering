"""Generic JSON case format (``"format": "iescore-case", "version": 1``) for arbitrary multi-energy systems.

Layout (every carrier and every device list is optional):

  electric: MATPOWER case format v2 as JSON arrays
      {"baseMVA": 100, "bus": [[...13 columns...]], "gen": [[...>= 10 columns...]],
       "branch": [[...>= 11 columns...]], "bus_labels": [...], "branch_labels": [...], "gen_labels": [...]}
  gas:   {"slack": <node>, "P_slack_kPa": 300, "rho": 0.71465, "nu": 1.5e-5, "rough_mm": 0.15,
          "T": 285.15, "T0": 273.15, "Z": 1,
          "nodes": [{"label": "N62", "load": 0, "supply": 0}, ...],          # m3/h
          "pipes": [{"label": "G1", "from": <node>, "to": <node>, "L_m": 550, "D_mm": 200}, ...]}
  heat / cold:
         {"mode": "heat"|"cool", "slack": <node>, "Ts_set": 120, "To": 70, "Ta": -5, "cp": 4.186,
          "rho": 943, "rough_mm": 0.5, "alpha": 0.3,
          "nodes": [{"label": "N62", "phi_MW": 0.0}, ...],   # net demand: load > 0, fixed source < 0
          "pipes": [{"label": "H1", "from": <node>, "to": <node>, "L_m": 150, "D_mm": 450, "U": 0.1}, ...]}
  devices: {"cchp": [{"gen_row": 1, "gas_node": <node>, "heat_node": <node>|null, "heat_MW": 10,
                      "cold_slack": true, "COP": 1.2, "eta_H": 0.9, "eta_Q": 0.5, "eta_E": 0.4, "LHV": 9.97}],
            "p2g": [{"bus": 110, "gas_node": <node>, "P_MW": 3, "eta": 0.56, "LHV": 9.97}],
            "eb": [{"heat_node": <node>, "bus": 79, "H_MW": 0, "E_MW": 0, "eta": 0.95, "cap_E_MW": 2.8}],
            "gb": [{"heat_node": <node>, "gas_node": <node>, "H_MW": 0, "G_m3h": 0}],
            "ts": [{"heat_node": <node>, "H_MW": 0}],
            "ec": [{"cold_node": <node>, "bus": 60, "C_MW": 0, "E_MW": 0}]}
  control: {"mode": "demo", "hs1_base": null}

<node> is a 0-based index or a node label of the carrier concerned; ``bus`` is a MATPOWER bus number and
``gen_row`` a 0-based row of the generator table.  Model profile constants (Reynolds convention, pressure
basis, 0.278 factor, ...) are chosen at solve time, not stored in the case.

Identity: ``meta.base_identity`` / ``meta.base_fingerprint`` (written by ``export-json``) name the base case;
IES134 exports also carry ``meta.input_rows`` (the seven input rows), from which a dataset-injection base is
rebuilt.  The identity of a loaded case is recomputed from its content when it is solved
(``iescore.identity``): an unchanged export keeps the base identity, any edited power, set point, device,
topology or control makes it ``derived/<base>+<hash>``, a stored base fingerprint that the legacy files do
not reproduce is ignored, a base that cannot be rebuilt here is reported as unverified, and a case without a
base is ``unregistered/<name>+<hash>``.

Privacy: exported files and the ``source_json`` record hold no absolute local paths (``iescore.pathutil``);
meta keys that start with '_' are in-memory only and never written.

Unknown keys: the version-1 loader reads exactly the keys listed above (``meta`` is free-form).  Any other key
-- a misspelt field, a per-pipe roughness, a pump list, an unknown device field -- is NOT read; the loader
warns (:class:`UnknownKeyWarning`, naming every such key path) and refuses the case under ``strict=True``
(CLI ``--strict-case``).  A non-strict load also records the collapsed key paths in
``case.meta['ignored_keys_v1']`` (e.g. ['heat.pipes[*].rough_mm (2x)', 'devices.heat_pump']), so summary.json
(``summary['case']``) of every run keeps the trace; the key exists only when something was ignored, is never
taken from a file and is never written by the exporters (the written file holds only what was read).  Loading,
fingerprints and solutions of cases without unknown keys are unchanged.

``version`` must be an integral JSON number (1 or 2; 1.0 is accepted as 1, 1.9, "1" or true are refused).
``meta.profile_requirements`` (free-form meta of version 1, checked here and enforced at solve time) states the
profile conventions of a case's answers, as in version 2 (:func:`iescore.profiles.requirement_problems`).

Version 2 (``"version": 2``, :mod:`iescore.jsoncase_v2`): closed objects, units in key names, a heat/cold
'model' block (friction law, nu, K per pipe, slack_mode), provenance and an optional 'expected' answers block;
:func:`case_from_dict` and :func:`load_json` dispatch on the version, ``dump_json(..., version=2)`` writes it.
"""
from __future__ import annotations

import dataclasses
import json
import re
import warnings
from pathlib import Path

import numpy as np

from .electric import ElectricNet
from .gas import GasNet
from .pathutil import public_path
from .system import CCHP, EB, EC, GB, P2G, TS, Control, Devices, MultiEnergyCase
from .thermal import ThermalNet

FORMAT = "iescore-case"
VERSION = 1


class UnknownKeyWarning(UserWarning):
    """A version-1 case holds keys that the loader does not read (they are ignored)."""


_DEV_CLASSES = {"cchp": CCHP, "p2g": P2G, "eb": EB, "gb": GB, "ts": TS, "ec": EC}
_V1_KEYS = {
    "top": {"format", "version", "name", "meta", "electric", "gas", "heat", "cold", "devices", "control"},
    "electric": {"baseMVA", "bus", "gen", "branch", "bus_labels", "branch_labels", "gen_labels"},
    "gas": {"slack", "P_slack_kPa", "rho", "nu", "rough_mm", "T", "T0", "Z", "nodes", "pipes"},
    "gas_node": {"label", "load", "supply"},
    "gas_pipe": {"label", "from", "to", "L_m", "D_mm"},
    "thermal": {"mode", "slack", "Ts_set", "To", "Ta", "cp", "rho", "rough_mm", "alpha", "nodes", "pipes"},
    "thermal_node": {"label", "phi_MW"},
    "thermal_pipe": {"label", "from", "to", "L_m", "D_mm", "U"},
}


def unknown_keys_v1(d: dict) -> list:
    """Key paths of a version-1 document that the loader does not read (``meta`` is free-form), e.g.
    'heat.pipes[3].rough_mm' or 'devices.heat_pump'."""
    out = []

    def check(obj, allowed, path):
        if isinstance(obj, dict):
            out.extend(f"{path}{k}" for k in obj if k not in allowed)

    check(d, _V1_KEYS["top"], "")
    e = d.get("electric")
    check(e, _V1_KEYS["electric"], "electric.")
    for key, node_k, pipe_k in (("gas", "gas_node", "gas_pipe"), ("heat", "thermal_node", "thermal_pipe"),
                                ("cold", "thermal_node", "thermal_pipe")):
        net = d.get(key)
        if not isinstance(net, dict):
            continue
        check(net, _V1_KEYS["gas" if key == "gas" else "thermal"], f"{key}.")
        for what, spec in (("nodes", node_k), ("pipes", pipe_k)):
            for i, it in enumerate(net.get(what) or []):
                check(it, _V1_KEYS[spec], f"{key}.{what}[{i}].")
    dv = d.get("devices")
    if isinstance(dv, dict):
        check(dv, set(_DEV_CLASSES), "devices.")
        for name, cls in _DEV_CLASSES.items():
            names = {f.name for f in dataclasses.fields(cls)}
            for i, it in enumerate(dv.get(name) or []):
                check(it, names, f"devices.{name}[{i}].")
    check(d.get("control"), {f.name for f in dataclasses.fields(Control)}, "control.")
    return out


def _collapse_paths(paths: list) -> list:
    """['heat.pipes[*].K_Pa_frozen (58x)', 'devices.heat_pump'] (indices collapsed, in first-seen order)."""
    counts = {}
    for p in paths:
        key = re.sub(r"\[\d+\]", "[*]", p)
        counts[key] = counts.get(key, 0) + 1
    return [f"{k} ({n}x)" if n > 1 else k for k, n in counts.items()]


def _summarize_paths(paths: list, limit: int = 20) -> str:
    """'heat.pipes[*].K_Pa_frozen (58x), devices.heat_pump' (see :func:`_collapse_paths`; at most ``limit`` items)."""
    items = _collapse_paths(paths)
    more = f", ... ({len(items) - limit} more)" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def _resolve(ref, labels, what):
    if isinstance(ref, str):
        try:
            return labels.index(ref)
        except ValueError:
            raise KeyError(f"{what}: unknown node label {ref!r}") from None
    return int(ref)


def _gas_from(d: dict) -> GasNet:
    nodes, pipes = d["nodes"], d["pipes"]
    labels = [str(n.get("label", f"G{i + 1}")) for i, n in enumerate(nodes)]
    return GasNet(load=[float(n.get("load", 0.0)) for n in nodes], supply=[float(n.get("supply", 0.0)) for n in nodes],
                  fn=[_resolve(p["from"], labels, "gas pipe") for p in pipes],
                  tn=[_resolve(p["to"], labels, "gas pipe") for p in pipes],
                  L_m=[float(p["L_m"]) for p in pipes], D_mm=[float(p["D_mm"]) for p in pipes],
                  slack=_resolve(d.get("slack", 0), labels, "gas slack"), P_slack=float(d.get("P_slack_kPa", 300.0)),
                  rho=float(d.get("rho", 0.71465)), nu=float(d.get("nu", 1.5e-5)), rough_mm=float(d.get("rough_mm", 0.15)),
                  T=float(d.get("T", 285.15)), T0=float(d.get("T0", 273.15)), Z=float(d.get("Z", 1.0)),
                  node_labels=labels, pipe_labels=[str(p.get("label", f"pipe{k + 1}")) for k, p in enumerate(pipes)])


def _thermal_from(d: dict, mode_default: str) -> ThermalNet:
    nodes, pipes = d["nodes"], d["pipes"]
    labels = [str(n.get("label", f"n{i + 1}")) for i, n in enumerate(nodes)]
    mode = d.get("mode", mode_default)
    defaults = {"heat": (120.0, 70.0, 943.0), "cool": (7.0, 12.0, 1000.0)}[mode]
    slack = _resolve(d.get("slack", 0), labels, f"{mode} slack")
    phi = np.array([float(n.get("phi_MW", 0.0)) for n in nodes])
    phi[slack] = 0.0
    return ThermalNet(fn=[_resolve(p["from"], labels, f"{mode} pipe") for p in pipes],
                      tn=[_resolve(p["to"], labels, f"{mode} pipe") for p in pipes],
                      L_m=[float(p["L_m"]) for p in pipes], D_mm=[float(p["D_mm"]) for p in pipes],
                      U=[float(p["U"]) for p in pipes], slack=slack, phi=phi,
                      Ts_set=float(d.get("Ts_set", defaults[0])), To=float(d.get("To", defaults[1])),
                      Ta=float(d.get("Ta", -5.0)), cp=float(d.get("cp", 4.186)), rho=float(d.get("rho", defaults[2])),
                      rough_mm=float(d.get("rough_mm", 0.5)), alpha=float(d.get("alpha", 0.3)), mode=mode,
                      node_labels=labels, pipe_labels=[str(p.get("label", f"pipe{k + 1}")) for k, p in enumerate(pipes)])


def case_from_dict(d: dict, strict: bool = False) -> MultiEnergyCase:
    """Build a case from a parsed iescore-case document (version 1 here; version 2 via :mod:`iescore.jsoncase_v2`,
    always strict).  Version 1: unknown keys give an :class:`UnknownKeyWarning` (they are not read), or a
    ValueError when ``strict``."""
    if d.get("format") != FORMAT:
        raise ValueError(f"not an {FORMAT} document (format={d.get('format')!r})")
    v = d.get("version")
    # an integral JSON number only (1, 1.0; not 1.9, "1" or true): a truncated version is never accepted
    version = int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() else None
    if version == 2:
        from .jsoncase_v2 import case_from_dict_v2
        return case_from_dict_v2(d)
    if version != VERSION:
        raise ValueError(f"unsupported {FORMAT} version {d.get('version')!r} (an integral number: 1 or 2)")
    unknown = unknown_keys_v1(d)
    ignored = []
    if unknown:
        text = _summarize_paths(unknown)
        if strict:
            raise ValueError(f"{FORMAT} version 1: {len(unknown)} unknown key(s), not read by the loader: {text}")
        warnings.warn(f"{FORMAT} version 1: {len(unknown)} unknown key(s) IGNORED by the loader: {text} "
                      "(strict=True / --strict-case refuses the case; version 2 carries per-pipe and model data)",
                      UnknownKeyWarning, stacklevel=2)
        ignored = _collapse_paths(unknown)
    e = d.get("electric")
    enet = None
    if e:
        enet = ElectricNet(float(e["baseMVA"]), e["bus"], e["gen"], e["branch"], bus_labels=list(e.get("bus_labels", [])),
                           branch_labels=list(e.get("branch_labels", [])), gen_labels=list(e.get("gen_labels", [])))
    gnet = _gas_from(d["gas"]) if d.get("gas") else None
    hnet = _thermal_from(d["heat"], "heat") if d.get("heat") else None
    cnet = _thermal_from(d["cold"], "cool") if d.get("cold") else None
    dv = d.get("devices", {}) or {}
    gl = gnet.node_labels if gnet else []
    hl = hnet.node_labels if hnet else []
    cl = cnet.node_labels if cnet else []

    def mk(cls, items, refs):
        out = []
        names = {f.name for f in dataclasses.fields(cls)}
        for it in items or []:
            kw = {k: (float(v) if isinstance(v, str) and v in ("inf", "-inf") else v) for k, v in it.items() if k in names}
            for key, labels in refs.items():
                if key in kw and kw[key] is not None:
                    kw[key] = _resolve(kw[key], labels, f"{cls.__name__}.{key}")
            out.append(cls(**kw))
        return out

    dev = Devices(cchp=mk(CCHP, dv.get("cchp"), {"gas_node": gl, "heat_node": hl}),
                  p2g=mk(P2G, dv.get("p2g"), {"gas_node": gl}),
                  eb=mk(EB, dv.get("eb"), {"heat_node": hl}),
                  gb=mk(GB, dv.get("gb"), {"heat_node": hl, "gas_node": gl}),
                  ts=mk(TS, dv.get("ts"), {"heat_node": hl}),
                  ec=mk(EC, dv.get("ec"), {"cold_node": cl}))
    ctrl = Control(**(d.get("control") or {}))
    meta = {k: v for k, v in dict(d.get("meta", {})).items() if not str(k).startswith("_")}
    meta.pop("identity", None)                       # never trust a stored identity label
    meta.pop("base_fingerprint_origin", None)
    meta.pop("ignored_keys_v1", None)                # a load record of THIS load only (below), never a stored one
    if "base_identity" in meta:
        meta["base_fingerprint_origin"] = "json"     # re-verified (rebuilt) where possible, see iescore.identity
    if "profile_requirements" in meta:               # enforced at solve time (iescore.system.solve_system)
        from .profiles import requirement_problems
        probs = requirement_problems(meta["profile_requirements"])
        if probs:
            raise ValueError(f"{FORMAT} version 1: " + "; ".join(probs))
    if ignored:                                      # non-strict load with unknown keys: kept with the case, so that
        meta["ignored_keys_v1"] = ignored            # summary['case'] records what was not read (absent otherwise)
    return MultiEnergyCase(name=str(d.get("name", "case")), electric=enet, gas=gnet, heat=hnet, cold=cnet, devices=dev,
                           control=ctrl, meta=meta, gen_labels=enet.gen_labels if enet else [])


def load_json(path, strict: bool = False) -> MultiEnergyCase:
    """Load an iescore-case JSON file (version 1 or 2; ``strict`` refuses unknown version-1 keys)."""
    case = case_from_dict(json.loads(Path(path).read_text(encoding="utf-8")), strict=strict)
    case.meta.setdefault("source_json", public_path(path))
    return case


def v2_only_features(case: MultiEnergyCase) -> list:
    """Features of ``case`` that version 1 cannot hold (writing version 1 would drop them)."""
    out = []
    for key, t in (("heat", case.heat), ("cold", case.cold)):
        if t is None:
            continue
        if t.friction != "shifrinson":
            out.append(f"{key}.friction={t.friction}")
        if t.slack_mode != "pin":
            out.append(f"{key}.slack_mode={t.slack_mode}")
        if np.ndim(t.rough_mm) != 0:
            out.append(f"{key}.rough_mm per pipe")
    return out


def case_to_dict(case: MultiEnergyCase) -> dict:
    bad = v2_only_features(case)
    if bad:
        raise ValueError(f"{FORMAT} version 1 cannot represent {bad}; write version 2 (dump_json(..., version=2))")
    d = {"format": FORMAT, "version": VERSION, "name": case.name,
         "meta": {k: v for k, v in case.meta.items()
                  if not str(k).startswith("_") and k not in ("base_fingerprint_origin", "ignored_keys_v1")
                  and isinstance(v, (str, int, float, bool, list, dict, type(None)))}}
    e = case.electric
    if e is not None:
        d["electric"] = {"baseMVA": e.baseMVA, "bus": e.bus.tolist(), "gen": e.gen.tolist(), "branch": e.branch.tolist(),
                         "bus_labels": e.bus_labels, "branch_labels": e.branch_labels, "gen_labels": e.gen_labels}
    g = case.gas
    if g is not None:
        d["gas"] = {"slack": int(g.slack), "P_slack_kPa": g.P_slack, "rho": g.rho, "nu": g.nu, "rough_mm": g.rough_mm,
                    "T": g.T, "T0": g.T0, "Z": g.Z,
                    "nodes": [{"label": (g.node_labels[i] if i < len(g.node_labels) else f"G{i + 1}"),
                               "load": float(g.load[i]), "supply": float(g.supply[i])} for i in range(g.n)],
                    "pipes": [{"label": (g.pipe_labels[k] if k < len(g.pipe_labels) else f"pipe{k + 1}"),
                               "from": int(g.fn[k]), "to": int(g.tn[k]), "L_m": float(g.L_m[k]), "D_mm": float(g.D_mm[k])}
                              for k in range(g.m)]}
    for key, t in (("heat", case.heat), ("cold", case.cold)):
        if t is None:
            continue
        d[key] = {"mode": t.mode, "slack": int(t.slack), "Ts_set": t.Ts_set, "To": t.To, "Ta": t.Ta, "cp": t.cp,
                  "rho": t.rho, "rough_mm": t.rough_mm, "alpha": t.alpha,
                  "nodes": [{"label": (t.node_labels[i] if i < len(t.node_labels) else f"n{i + 1}"),
                             "phi_MW": float(t.phi[i])} for i in range(t.n)],
                  "pipes": [{"label": (t.pipe_labels[k] if k < len(t.pipe_labels) else f"pipe{k + 1}"),
                             "from": int(t.fn[k]), "to": int(t.tn[k]), "L_m": float(t.L_m[k]), "D_mm": float(t.D_mm[k]),
                             "U": float(t.U[k])} for k in range(t.m)]}

    def ser(items):
        out = []
        for it in items:
            row = dataclasses.asdict(it)
            for k, v in row.items():
                if isinstance(v, float) and not np.isfinite(v):
                    row[k] = None if np.isnan(v) else ("inf" if v > 0 else "-inf")
            out.append(row)
        return out

    dv = case.devices
    d["devices"] = {k: ser(getattr(dv, k)) for k in ("cchp", "p2g", "eb", "gb", "ts", "ec")}
    d["control"] = dataclasses.asdict(case.control)
    return d


def dump_json(case: MultiEnergyCase, path, version: int = VERSION) -> Path:
    """Write ``case`` as an iescore-case file of ``version`` 1 (default) or 2."""
    path = Path(path)
    if version == 2:
        from .jsoncase_v2 import case_to_dict_v2
        d = case_to_dict_v2(case)
    elif version == VERSION:
        d = case_to_dict(case)
    else:
        raise ValueError(f"unsupported {FORMAT} version {version!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return path
