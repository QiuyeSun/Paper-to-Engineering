"""S9 JSON schemas and their validator (standard library only).

    load(name) -> dict                      the schema of one document kind
    validate(instance, name) -> [str]       errors ("$.path: message"); [] = valid
    check(instance, name)                   raises SchemaError on the first errors
    sha256(name) / all_sha256()             pins of the schema files
    name_for(schema_id) -> name             'ai4r-s9-ledger/1' -> 'ledger'

Names (file, document identifier in the instance's "schema" field):
    method_card      method_card.v1.schema.json      ai4r-method-card/1   (agent session A; human-approved)
    method_manifest  method_manifest.v1.schema.json  ai4r-method/1        (methods/<paper_id>/method.yaml)
    ledger           ledger.v1.schema.json           ai4r-s9-ledger/1     (input ledger A0, A1, ...)
    fills            fills.v1.schema.json            ai4r-s9-fills/1      (agent session B; a JSON array)
    case             case.v1.schema.json             ai4r-s9-case/1       (resolved case, written by inputs/case.py)
    policy           policy.v1.schema.json           ai4r-s9-policy/1     (papers/<id>/policy.yaml after yaml load)
    job              job.v1.schema.json              ai4r-s9-job/1        (driver input), and the driver outputs
                                                     ai4r-s9-outcome/1, ai4r-s9-counters/1, ai4r-s9-audit/1,
                                                     ai4r-s9-probe/1 (selected by their "schema" field)
    trace            trace.v1.schema.json            ai4r-s9-trace/1      (meta_json inside trace.npz)
    verdict          verdict.v1.schema.json          ai4r-s9-verdict/1
    status           status.v1.schema.json           ai4r-repro-status/1  (result/status.json)

Units (A9): paperflow/read/schema/units.v1.json is read-only for S9 and lacks the pipe resistance K ('Pa s2/kg2').
units_s9.json is S9's extension table in the same format; every S9 unit check uses both:

    s9_units(base=None) -> S9Units          units.v1 (paperflow.read.validate.Units, or the staged pf_read_validate
                                            when base is None) plus units_s9.json: canon, canon_ci, dim,
                                            dims_compatible, to_base, convert, canonical, aliases
    units_extension() -> dict               the parsed units_s9.json (empty tables when the file is absent)

Inside a sandbox this package is staged as `ai4r_schema` (kit/__init__.py stage_kit); it never imports paperflow
(s9_units(None) imports paperflow.read.validate in the repository and the staged pf_read_validate in a sandbox).
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path

try:                                    # package mode (paperflow.repro.schema or staged ai4r_schema)
    from . import vocab
    from .validator import errors as _errors
except ImportError:                     # pragma: no cover - imported as a plain module next to the files
    import vocab  # type: ignore
    from validator import errors as _errors  # type: ignore

HERE = Path(__file__).resolve().parent
SCHEMAS = {name: (f"{name}.v1.schema.json", sid) for name, sid in vocab.SCHEMA_IDS.items()}
JOB_DOCUMENTS = (vocab.SCHEMA_IDS["job"],) + tuple(vocab.JOB_OUTPUT_IDS.values())
_CACHE: dict = {}


class SchemaError(ValueError):
    def __init__(self, name: str, errs: list):
        self.name, self.errors = name, list(errs)
        super().__init__(f"{name}: {len(errs)} schema error(s): " + "; ".join(errs[:5]))


def path(name: str) -> Path:
    if name not in SCHEMAS:
        raise KeyError(f"unknown schema {name!r}; known: {sorted(SCHEMAS)}")
    return HERE / SCHEMAS[name][0]


def load(name: str) -> dict:
    if name not in _CACHE:
        _CACHE[name] = json.loads(path(name).read_text(encoding="utf-8"))
    return _CACHE[name]


def validate(instance, name: str, limit: int = 200) -> list:
    """Errors of `instance` against schema `name` ([] when valid)."""
    return _errors(instance, load(name), limit=limit)


def check(instance, name: str) -> None:
    errs = validate(instance, name)
    if errs:
        raise SchemaError(name, errs)


def sha256(name: str) -> str:
    return hashlib.sha256(path(name).read_bytes()).hexdigest()


def all_sha256() -> dict:
    return {SCHEMAS[n][0]: sha256(n) for n in sorted(SCHEMAS)}


def name_for(schema_id: str) -> str:
    for n, (_, sid) in SCHEMAS.items():
        if sid == schema_id:
            return n
    if schema_id in JOB_DOCUMENTS:
        return "job"
    raise KeyError(f"no S9 schema has the identifier {schema_id!r}")


def validate_document(doc) -> list:
    """Validate a document by its own "schema" field (a JSON array is taken as fills)."""
    if isinstance(doc, list):
        return validate(doc, "fills")
    sid = doc.get("schema") if isinstance(doc, dict) else None
    if not isinstance(sid, str):
        return ["$: no 'schema' field"]
    try:
        return validate(doc, name_for(sid))
    except KeyError as e:
        return [f"$.schema: {e.args[0]}"]


# ===================================================================================================== units (A9)
UNITS_S9_FILE = "units_s9.json"
_UNITS_EXT: dict = {}


def units_extension() -> dict:
    """The S9 unit extension table (units_s9.json next to this file): {canonical, aliases, compatible_dims}."""
    if not _UNITS_EXT:
        p = HERE / UNITS_S9_FILE
        d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        _UNITS_EXT.update({"canonical": dict(d.get("canonical") or {}), "aliases": dict(d.get("aliases") or {}),
                           "compatible_dims": {k: list(v) for k, v in (d.get("compatible_dims") or {}).items()},
                           "present": p.is_file()})
    return _UNITS_EXT


def _unit_key(u) -> str:
    """The spelling normalisation of paperflow.read.validate.Units._key (NFKC, micro sign, superscripts, middle dots
    as spaces, collapsed whitespace)."""
    u = unicodedata.normalize("NFKC", str(u)).replace("\u03bc", "\u00b5").replace("\u00b2", "2").replace("\u00b3", "3")
    u = u.replace("\u00b7", " ").replace("\u22c5", " ")
    return re.sub(r"\s+", " ", u).strip()


class S9Units:
    """units.v1 (a paperflow.read.validate.Units) plus the S9 extension table, with the same query methods.

    A unit of units.v1 resolves exactly as there; a unit unknown to units.v1 is looked up in units_s9.json (canonical
    names and aliases, after the same spelling normalisation).  A name defined in both tables is refused."""

    def __init__(self, base, ext=None):
        ext = units_extension() if ext is None else ext
        self.base = base
        ecan, eali = dict(ext.get("canonical") or {}), dict(ext.get("aliases") or {})
        known = set(base.canonical) | set(base.aliases)
        clash = sorted((set(ecan) | set(eali)) & known)
        if clash:
            raise ValueError(f"units_s9.json redefines units.v1 names {clash}")
        bad = sorted(a for a, c in eali.items() if c not in ecan)
        if bad:
            raise ValueError(f"units_s9.json aliases {bad} name no canonical unit of the extension")
        self.canonical = dict(base.canonical)
        self.canonical.update(ecan)
        self.aliases = dict(base.aliases)
        self.aliases.update(eali)
        self.compatible = {k: set(v) for k, v in (getattr(base, "compatible", {}) or {}).items()}
        for k, v in (ext.get("compatible_dims") or {}).items():
            self.compatible.setdefault(k, set()).update(v)
        self._ext = {}
        for k in ecan:
            self._ext.setdefault(_unit_key(k), k)
        for a, c in eali.items():
            self._ext.setdefault(_unit_key(a), c)
        self._ext_ci = {}
        for k, c in self._ext.items():
            for v in (k.casefold(), k.casefold().replace("_", "").replace("{", "").replace("}", "")):
                self._ext_ci.setdefault(v, set()).add(c)

    def canon(self, u):
        """Canonical unit for u (units.v1 first, then the extension), or None if unknown."""
        c = self.base.canon(u)
        if c is not None or u is None:
            return c
        k = _unit_key(u)
        return self._ext.get(k) or self._ext.get(re.sub(r"\s*/\s*", "/", k))

    def canon_ci(self, u):
        c = self.base.canon_ci(u) if hasattr(self.base, "canon_ci") else None
        if c is not None or u is None:
            return c
        k = _unit_key(u).casefold()
        hit = self._ext_ci.get(k) or self._ext_ci.get(k.replace("_", "").replace("{", "").replace("}", ""))
        return next(iter(hit)) if hit and len(hit) == 1 else None

    def dim(self, u):
        c = self.canon(u)
        return self.canonical[c]["dim"] if c else None

    def dims_compatible(self, a: str, b: str) -> bool:
        return a == b or b in self.compatible.get(a, ()) or a in self.compatible.get(b, ())

    def to_base(self, value: float, u):
        c = self.canon(u)
        if c is None:
            return None
        d = self.canonical[c]
        return value * d["factor"] + d.get("offset", 0.0)

    def convert(self, value: float, unit, to_unit):
        """value in `unit` expressed in `to_unit`, or None if unknown or of incompatible dimensions."""
        cu = self.canon(unit if unit not in (None, "") else "1")
        ct = self.canon(to_unit if to_unit not in (None, "") else "1")
        if cu is None or ct is None:
            return None
        a, b = self.canonical[cu], self.canonical[ct]
        if not self.dims_compatible(a["dim"], b["dim"]):
            return None
        base = value * a["factor"] + a.get("offset", 0.0)
        return (base - b.get("offset", 0.0)) / b["factor"]


def s9_units(base=None) -> S9Units:
    """units.v1 plus units_s9.json.  `base` is a paperflow.read.validate.Units (or an S9Units, returned as is); None
    loads units.v1 through paperflow.read.validate in the repository, else the staged pf_read_validate."""
    if isinstance(base, S9Units):
        return base
    if base is None:
        try:
            from paperflow.read import validate as V  # type: ignore
        except ImportError:
            import pf_read_validate as V  # type: ignore
        base = V.Units(V._default_file("units.v1.json"))
    return S9Units(base)

