"""Concept -> IES-Results quantity mapping (mapping/concepts.v1.json) and the declared unit conversions
(mapping/units.v1.json).

A figure spec names *concepts* (voltage_magnitude, supply_temperature, mass_flow, pipe_cooling_loss,
residual_per_iteration, ...).  The mapping turns a concept and a carrier into ordered *alternatives*; an alternative is
one IES-Results quantity (table, quantity, unit) or a declared combination of quantities ('sum', with sign -1 only to
apply a sign convention).  Every term carries a phrase that must occur in the English description of that quantity in
the iesresults dictionary (the core catalog, or the dictionary of the adapter the term names: the module attribute
EXTRA_DICTIONARY or the function extra_dictionary() of the module registered in ADAPTER_DICTIONARIES), so the mapping
cannot silently drift from the meaning and sign convention of the stored values (:func:`check_against_dictionary`).
A term that names an adapter binds a package only when the package's own dictionary table describes that quantity with
the term's phrase (paperflow.plot.bind), so a quantity name that two adapters use with different meanings
(coupling_mismatch of barry-liu2016 and of s9-repro) never binds across them.  An adapter whose dictionary module is
not in this tree (a public tree without it) is reported as unavailable; :func:`check_against_dictionary` then skips
its terms and lists them in ``skipped``.

Units are converted only through units.v1.json: value_out = value_in * factor + offset.  A term marked
``"difference": true`` (a temperature difference or change in K, e.g. the per-iteration update dT_inf) is converted
with the factor only (K -> degC: factor 1, offset 0); every term in K must be so marked, because every absolute
temperature of IES-Results is in degC.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONCEPTS_FILE = HERE / "mapping" / "concepts.v1.json"
UNITS_FILE = HERE / "mapping" / "units.v1.json"
MAPPING_SCHEMA = "paperflow-plot-mapping/v1"
UNITS_SCHEMA = "paperflow-plot-units/v1"
AXIS_CONCEPTS = ("element", "route_position", "time", "time_index", "scenario_parameter", "iteration", "series")
CONCEPT_KINDS = ("quantity", "convergence", "history")
# adapter name -> module holding its dictionary (terms that are not in the core catalog): a module attribute
# EXTRA_DICTIONARY, or a function extra_dictionary() returning it.  Keep this assignment on ONE line: extract.py
# empties it with a line regex in the agent sandbox's copy of this file.
ADAPTER_DICTIONARIES = {"barry-liu2016": "iesresults.adapters.barry_liu2016", "s9-repro": "paperflow.repro.export.export"}


class MappingError(ValueError):
    """The mapping files are inconsistent, or a concept / carrier / unit is not mapped."""


class AdapterUnavailable(MappingError):
    """The dictionary module registered for an adapter is not in this tree (e.g. a tree without paperflow.repro)."""


class ConceptRefused(MappingError):
    """The concept would invert a sign convention on this carrier (e.g. a heat-loss concept on a cold network)."""


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Mapping:
    def __init__(self, concepts_file=None, units_file=None):
        self.concepts_file = Path(concepts_file or CONCEPTS_FILE)
        self.units_file = Path(units_file or UNITS_FILE)
        self.doc = json.loads(self.concepts_file.read_text(encoding="utf-8"))
        self.units_doc = json.loads(self.units_file.read_text(encoding="utf-8"))
        if self.doc.get("schema") != MAPPING_SCHEMA:
            raise MappingError(f"{self.concepts_file}: schema {self.doc.get('schema')!r} is not {MAPPING_SCHEMA}")
        if self.units_doc.get("schema") != UNITS_SCHEMA:
            raise MappingError(f"{self.units_file}: schema {self.units_doc.get('schema')!r} is not {UNITS_SCHEMA}")
        self.concepts = self.doc["concepts"]
        self.units = list(self.units_doc["units"])
        self.conv = {}
        for c in self.units_doc["conversions"]:
            k = (c["from"], c["to"])
            if k in self.conv:
                raise MappingError(f"units: duplicate conversion {k}")
            if c["from"] not in self.units or c["to"] not in self.units:
                raise MappingError(f"units: conversion {k} names a unit outside the unit list")
            self.conv[k] = (float(c["factor"]), float(c["offset"]))
        for cid, c in self.concepts.items():
            if cid in AXIS_CONCEPTS:
                raise MappingError(f"concept {cid!r} shadows an axis concept")
            if c.get("kind") not in CONCEPT_KINDS:
                raise MappingError(f"concept {cid}: kind {c.get('kind')!r}")
            if c.get("resolve") not in ("first_complete", "per_element"):
                raise MappingError(f"concept {cid}: resolve {c.get('resolve')!r}")
            for carrier, ent in c["carriers"].items():
                for alt in ent["alternatives"]:
                    if alt.get("combine") not in ("single", "sum") or alt.get("sign") not in (1, -1):
                        raise MappingError(f"concept {cid} ({carrier}): combine / sign {alt}")
                    if alt["combine"] == "single" and len(alt["terms"]) != 1:
                        raise MappingError(f"concept {cid} ({carrier}): 'single' needs one term")
                    if c["kind"] == "history" and alt["combine"] != "single":
                        raise MappingError(f"concept {cid} ({carrier}): a per-iteration concept maps to single "
                                           "quantities (the binder reads one convergence_history quantity)")
                    units = {t["unit"] for t in alt["terms"]}
                    if len(units) != 1:
                        raise MappingError(f"concept {cid} ({carrier}): terms of one alternative differ in unit {units}")
                    diffs = {bool(t.get("difference")) for t in alt["terms"]}
                    if len(diffs) != 1:
                        raise MappingError(f"concept {cid} ({carrier}): terms of one alternative mix differences and "
                                           "absolute values")
                    for t in alt["terms"]:
                        if t["unit"] not in self.units:
                            raise MappingError(f"concept {cid}: unit {t['unit']!r} is not in units.v1.json")
                        if t["unit"] == "K" and not t.get("difference"):
                            raise MappingError(f"concept {cid} ({carrier}) {t['quantity']}: a term in K is a temperature "
                                               "difference in IES-Results and must carry \"difference\": true")

    # ------------------------------------------------------------------ identity
    @property
    def version(self) -> str:
        return self.doc["version"]

    def record(self) -> dict:
        return {"concepts_file": "paperflow/plot/mapping/" + self.concepts_file.name, "version": self.version,
                "sha256": _sha256(self.concepts_file), "units_file": "paperflow/plot/mapping/" + self.units_file.name,
                "units_version": self.units_doc["version"], "units_sha256": _sha256(self.units_file)}

    # ------------------------------------------------------------------ concepts
    def concept(self, cid: str) -> dict:
        try:
            return self.concepts[cid]
        except KeyError:
            raise MappingError(f"unknown concept {cid!r} (python -m paperflow.plot list-concepts)") from None

    def is_quantity(self, cid: str) -> bool:
        return cid in self.concepts

    def carriers(self, cid: str) -> list:
        return list(self.concept(cid)["carriers"])

    def pick_carrier(self, cid: str, carrier=None) -> str:
        c = self.concept(cid)
        if carrier is None:
            if len(c["carriers"]) != 1:
                raise MappingError(f"concept {cid!r} exists for carriers {sorted(c['carriers'])}: the series must name "
                                   "one ('carrier')")
            return next(iter(c["carriers"]))
        if carrier in (c.get("refused") or {}):
            raise ConceptRefused(f"concept {cid!r} is refused on carrier {carrier!r}: {c['refused'][carrier]}")
        if carrier not in c["carriers"]:
            raise MappingError(f"concept {cid!r} is not mapped for carrier {carrier!r} (mapped: {sorted(c['carriers'])})")
        return carrier

    def alternatives(self, cid: str, carrier: str) -> list:
        return self.concept(cid)["carriers"][self.pick_carrier(cid, carrier)]["alternatives"]

    def native_unit(self, cid: str, carrier: str) -> str:
        return self.alternatives(cid, carrier)[0]["terms"][0]["unit"]

    def units_of(self, cid: str, carrier: str) -> set:
        return {a["terms"][0]["unit"] for a in self.alternatives(cid, carrier)}

    def is_difference(self, cid: str, carrier: str) -> bool:
        """True when the concept's values on this carrier are differences / changes (converted without an offset)."""
        return any(t.get("difference") for a in self.alternatives(cid, carrier) for t in a["terms"])

    # ------------------------------------------------------------------ units
    def convertible(self, frm: str, to: str) -> bool:
        return frm == to or (frm, to) in self.conv

    def conversion(self, frm: str, to: str, difference: bool = False) -> tuple:
        """(factor, offset) of a declared conversion; MappingError when none is declared.  A difference (``difference``
        True: a temperature change in K) is converted with the factor only: offset 0."""
        if frm == to:
            return 1.0, 0.0
        try:
            f, o = self.conv[(frm, to)]
        except KeyError:
            raise MappingError(f"no declared unit conversion {frm!r} -> {to!r} (paperflow/plot/mapping/units.v1.json)") \
                from None
        return (f, 0.0) if difference else (f, o)

    # ------------------------------------------------------------------ listing
    def listing(self) -> list:
        out = []
        for cid in sorted(self.concepts):
            c = self.concepts[cid]
            for carrier, ent in c["carriers"].items():
                alts = []
                for a in ent["alternatives"]:
                    alts.append({"combine": a["combine"], "sign": a["sign"],
                                 "terms": [{k: t[k] for k in ("table", "quantity", "unit") if k in t} |
                                           ({"adapter": t["adapter"]} if "adapter" in t else {}) for t in a["terms"]]})
                out.append({"concept": cid, "kind": c["kind"], "element_type": c["element_type"], "carrier": carrier,
                            "difference": any(t.get("difference") for a in ent["alternatives"] for t in a["terms"]),
                            "label_en": c["label_en"], "label_zh": c["label_zh"], "resolve": c["resolve"],
                            "alternatives": alts, "sign": c.get("sign"), "synonyms": c.get("synonyms", []),
                            "refused": c.get("refused") or {}})
        return out


def _extra_dictionary(adapter: str) -> dict:
    """The dictionary of a registered adapter: its module's EXTRA_DICTIONARY, else the result of its callable
    extra_dictionary().  AdapterUnavailable when the module (or a package above it) is not in this tree; MappingError
    when the adapter is not registered or its module provides neither form."""
    import importlib
    mod_name = ADAPTER_DICTIONARIES.get(adapter)
    if mod_name is None:
        raise MappingError(f"term names adapter {adapter!r}, which has no registered dictionary")
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as exc:
        parts = mod_name.split(".")
        if exc.name in {".".join(parts[:k]) for k in range(1, len(parts) + 1)}:
            raise AdapterUnavailable(f"adapter {adapter!r}: its dictionary module {mod_name} is not in this tree "
                                     f"({exc})") from None
        raise                                  # a dependency of a present module is missing: a real error
    extra = getattr(mod, "EXTRA_DICTIONARY", None)
    if extra is None:
        fn = getattr(mod, "extra_dictionary", None)
        if not callable(fn):
            raise MappingError(f"adapter {adapter!r}: {mod_name} has neither EXTRA_DICTIONARY nor extra_dictionary()")
        extra = fn()
    if not isinstance(extra, dict):
        raise MappingError(f"adapter {adapter!r}: the dictionary of {mod_name} is a {type(extra).__name__}, not a dict")
    return extra


def check_against_dictionary(mapping: Mapping | None = None, skipped: list | None = None) -> list:
    """Problems of the mapping against the iesresults dictionary (empty list = consistent): every term's (table,
    element_type, carrier, quantity) has an entry with the same unit, and the term's phrase occurs in its English
    description.  An element_type 'system' term of a long table is looked up as element_type 'system'.  Terms of an
    adapter whose dictionary module is not in this tree (:class:`AdapterUnavailable`) cannot be checked here: they are
    skipped, and listed in ``skipped`` when a list is given."""
    from iesresults.dictionary import lookup
    m = mapping or Mapping()
    probs = []
    extras = {}
    for cid, c in m.concepts.items():
        et = c["element_type"]
        for carrier, ent in c["carriers"].items():
            for alt in ent["alternatives"]:
                for t in alt["terms"]:
                    where = f"{cid} [{carrier}] {t['table']}:{et}:{t['quantity']}"
                    extra = None
                    if "adapter" in t:
                        if t["adapter"] not in extras:
                            try:
                                extras[t["adapter"]] = _extra_dictionary(t["adapter"])
                            except AdapterUnavailable as exc:
                                extras[t["adapter"]] = exc
                        extra = extras[t["adapter"]]
                        if isinstance(extra, AdapterUnavailable):
                            if skipped is not None:
                                skipped.append(f"{where} (adapter {t['adapter']}): not checked, {extra}")
                            continue
                    ent_d = lookup(et, carrier, t["quantity"], extra=extra, table=t["table"])
                    if ent_d is None:
                        probs.append(f"{where}: no dictionary entry")
                        continue
                    if ent_d[0] != t["unit"]:
                        probs.append(f"{where}: unit {t['unit']!r}, dictionary {ent_d[0]!r}")
                    if t["phrase"].lower() not in ent_d[2].lower():
                        probs.append(f"{where}: phrase {t['phrase']!r} not in the dictionary text {ent_d[2]!r}")
        for carrier in (c.get("refused") or {}):
            if carrier in c["carriers"]:
                probs.append(f"{cid}: carrier {carrier} both mapped and refused")
    return probs


_DEFAULT = None


def default_mapping() -> Mapping:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Mapping()
    return _DEFAULT
