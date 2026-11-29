"""ResolvedCase: the read-only view of an ai4r-s9-case/1 document that components receive.

    case = ResolvedCase(json.load(open("case.json")))
    case.case_id, case.paper_id, case.kind
    case.carriers["electric"]["bus"]          # nested mappings are read-only; lists become tuples
    case.param("heat.ambient_temperature")    # value; the access is recorded (case.accessed_params)
    case.param("heat.x", 0.37)                # an absent key returns the default and is recorded as DEFAULTED
                                              # (case.defaulted_params): the ledger tier L1 fails on any such key
    case.unit(key), case.ledger_id(key), case.has_param(key), case.starts["S0"]
    case.derive(case_id=..., carriers=..., params=...) -> ResolvedCase   (for CaseTransform; kind 'derived')

Every parameter a component reads goes through param(); the job driver writes the recorded keys to outcome.json
(accessed_params) so the ledger tier can trace each used value to a ledger id, and the keys for which a default was
returned instead of a case value (defaulted_params, interface I1): a value that came from candidate code rather than
from the ledger.

Coupling units: case.carriers["coupling"][i]["params"] is a ParamsView.  Its reads are not logged (the unit params
mirror the ledgered coupling[<id>].* keys), but get(name, default) on a name the unit does not have returns the default
and records 'case.carriers.coupling[<id>].params:<name>' in defaulted_params, like param(key, default).

Absent names (S9 harden round 5, SEC-3): every API question about a name the case or card does not give is recorded
the same way as a default, because the answer selects a fallback in candidate code: has_param(key) and `key in
case.param_keys` with key absent, `key in case` / case.get(key, d) / case[key] for a parameter key (a key with a '.' or
'[', never a document field), param(key) with no default on an absent key (recorded before the KeyError, so a caught
KeyError cannot hide the fallback), and `name in view` / view[name] on a unit's ParamsView.  SolveOpts and CouplingSpec
do the same.  Copies taken out of the API's sight (dict(opts.constants), iteration over case.param_keys) cannot be
recorded; the static scan's S2 rule DEFAULT_FALLBACK (kit/static_scan.py) refuses them.  Trusted API code reads
optional names with _peek / _has (no record).

The parameter records are not a field of the view (S9 harden round 7, SEC-1): case['params'], case.get('params'),
`'params' in case`, iteration, len(), dict(case), case.items() / values() and the coupling's case know only the other
document fields, and the plain-dict export is the trusted _to_dict() (the job driver writes a case transform's result
with it; a CaseTransform builds its case with derive()).  A plain copy of the records would let candidate code search
them and substitute a default for an absent key without any API call seeing the question, so every parameter value
reaches candidate code through param(key) (recorded) and every key through param_keys (questions recorded).

Default sink (harness only): every default-returning read of any ResolvedCase, CouplingSpec or SolveOpts in the
process is also added to the set the job driver installs (_install_default_sink), so a default read on an object the
candidate built itself (case.derive(...), SolveOpts(tol=..., max_iter=...)) still reaches outcome.json.
"""
from __future__ import annotations

import copy
from types import MappingProxyType
from typing import Callable, Iterator, Mapping, Optional

from .errors import _Sealable

_MISSING = object()
_RECORDS = "params"                # the document field of the parameter records: not part of the candidate view
_DEFAULT_SINKS: list = []          # harness hook (kit/driver.py): the running job's set of defaulted keys


def _install_default_sink(sink: Optional[set]) -> None:
    """Harness only: from now on every recorded default in this process is also added to `sink` (None: no sink)."""
    _DEFAULT_SINKS[:] = [] if sink is None else [sink]


def _note_default(key: str) -> None:
    for sink in _DEFAULT_SINKS:
        sink.add(key)


def _peek(m, key, default=None):
    """Trusted API code only: m[key] when present, else `default`, without recording anything (ParamsView,
    CouplingParams and OptsParams keep their data in _data; any other mapping is read directly)."""
    data = getattr(m, "_data", m)
    return data[key] if key in data else default


def _has(m, key) -> bool:
    """Trusted API code only: `key in m` without recording an absent name."""
    return key in getattr(m, "_data", m)


class ParamsView(Mapping):
    """A read-only mapping {name: value} whose default-returning reads are recorded.

    get(name[, default]) on a missing name returns the default and calls on_default(name) (a value the ledger never
    saw); `name in view` with the name absent and view[name] on a missing name (before its KeyError) call it too (the
    answer selects a fallback).  Reads of present names, len(), iteration and items() are not recorded.  Copies are the
    view itself (the data is read-only; the record is shared)."""

    __slots__ = ("_data", "_on_default")

    def __init__(self, data: Optional[Mapping], on_default: Callable):
        self._data = data if isinstance(data, MappingProxyType) else MappingProxyType(dict(data or {}))
        self._on_default = on_default

    def __getitem__(self, key):
        if key not in self._data:
            self._on_default(str(key))
            raise KeyError(key)
        return self._data[key]

    def get(self, key, default=None):
        if key in self._data:
            return self._data[key]
        self._on_default(str(key))
        return default

    def __contains__(self, key) -> bool:
        if key in self._data:
            return True
        self._on_default(str(key))
        return False

    def __iter__(self) -> Iterator:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __repr__(self) -> str:
        return f"{type(self).__name__}({dict(self._data)!r})"


def _freeze(x):
    if isinstance(x, Mapping):
        return MappingProxyType({str(k): _freeze(v) for k, v in x.items()})
    if isinstance(x, (list, tuple)):
        return tuple(_freeze(v) for v in x)
    return x


def _thaw(x):
    if isinstance(x, Mapping):
        return {k: _thaw(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_thaw(v) for v in x]
    return x


def _param_like(key) -> bool:
    """A parameter key ('heat.x', 'coupling[u1].z'), never a document field name ('starts', 'derived_from')."""
    return isinstance(key, str) and not key.isidentifier()


class _ParamKeys(tuple):
    """case.param_keys: a tuple of the case's parameter keys whose questions about an absent key record it as
    defaulted (like has_param): `key in`, count(key) == 0, index(key) before its ValueError; a slice keeps the record.
    Iteration, len() and integer indexing record nothing."""

    def __new__(cls, keys=(), on_absent: Optional[Callable] = None):
        t = super().__new__(cls, keys)
        t._on_absent = on_absent
        return t

    def _absent(self, key) -> None:
        if self._on_absent is not None:
            self._on_absent(str(key))

    def __contains__(self, key) -> bool:
        if tuple.__contains__(self, key):
            return True
        self._absent(key)
        return False

    def count(self, key) -> int:
        n = tuple.count(self, key)
        if not n:
            self._absent(key)
        return n

    def index(self, key, *args) -> int:
        if not tuple.__contains__(self, key):
            self._absent(key)
        return tuple.index(self, key, *args)

    def __getitem__(self, i):
        r = tuple.__getitem__(self, i)
        return _ParamKeys(r, self._on_absent) if isinstance(i, slice) else r


class ResolvedCase(_Sealable, Mapping):
    """Immutable mapping over the case document with parameter access logging."""

    def __init__(self, doc: Mapping):
        if not isinstance(doc, Mapping):
            raise TypeError("ResolvedCase needs a mapping (an ai4r-s9-case/1 document)")
        for k in ("case_id", "carriers", "params"):
            if k not in doc:
                raise ValueError(f"case document without {k!r}")
        self._accessed: set = set()
        self._defaulted: set = set()
        self._doc = self._with_unit_views(_freeze(copy.deepcopy(dict(doc))))
        params = {}
        for p in self._doc.get("params", ()):
            key = p["key"]
            if key in params:
                raise ValueError(f"case parameter {key!r} listed twice")
            params[key] = p
        self._params = MappingProxyType(params)
        self._param_keys = _ParamKeys(params, self._default)

    def _with_unit_views(self, doc: Mapping) -> Mapping:
        """carriers.coupling[i].params as ParamsView (defaults recorded as case.carriers.coupling[<id>].params:<k>)."""
        car = doc.get("carriers")
        units = car.get("coupling") if isinstance(car, Mapping) else None
        if not isinstance(units, tuple):
            return doc
        out = []
        for u in units:
            if isinstance(u, Mapping) and isinstance(u.get("params"), Mapping):
                prefix = f"case.carriers.coupling[{u.get('id')}].params:"
                u = MappingProxyType(dict(u, params=ParamsView(u["params"],
                                                               lambda k, p=prefix: self._default(p + k))))
            out.append(u)
        return MappingProxyType(dict(doc, carriers=MappingProxyType(dict(car, coupling=tuple(out)))))

    def _default(self, key: str) -> None:
        self._defaulted.add(key)
        _note_default(key)

    # ------------------------------------------------------------------ mapping protocol
    def __getitem__(self, k):
        if k == _RECORDS:
            raise KeyError("case['params'] is not part of the case view: read a parameter with case.param(key) and "
                           "its keys with case.param_keys")
        if k not in self._doc and _param_like(k):
            self._default(k)                     # case['heat.x']: a parameter asked of the document (KeyError)
        return self._doc[k]

    def __contains__(self, k) -> bool:
        if k in self._doc and k != _RECORDS:
            return True
        if _param_like(k):
            self._default(k)                     # `'heat.x' in case` selects a fallback: recorded like has_param
        return False

    def get(self, k, default=None):
        if k in self._doc and k != _RECORDS:
            return self._doc[k]
        if _param_like(k):
            self._default(k)                     # case.get('heat.x', d): a default for a parameter key
        return default

    def __iter__(self):
        return (k for k in self._doc if k != _RECORDS)

    def __len__(self):
        return len(self._doc) - (1 if _RECORDS in self._doc else 0)

    # ------------------------------------------------------------------ fields
    @property
    def case_id(self) -> str:
        return self._doc["case_id"]

    @property
    def paper_id(self) -> str:
        return self._doc.get("paper_id", "")

    @property
    def kind(self) -> str:
        return self._doc.get("kind", "original")

    @property
    def carriers(self) -> Mapping:
        return self._doc["carriers"]

    @property
    def starts(self) -> Mapping:
        return self._doc.get("starts", MappingProxyType({}))

    @property
    def param_keys(self) -> tuple:
        """The case's parameter keys (a tuple; `key in case.param_keys` with key absent is recorded as defaulted)."""
        return self._param_keys

    def has_param(self, key: str) -> bool:
        """True when the case gives `key`.  An absent key is recorded in defaulted_params: the answer selects a
        fallback in the caller, a value the ledger never saw (S9 harden round 5, SEC-3)."""
        if key in self._params:
            return True
        self._default(str(key))
        return False

    def _has(self, key: str) -> bool:
        """Trusted API code only (CouplingSpec.param): membership without a record."""
        return key in self._params

    def param(self, key: str, default=_MISSING):
        """The case value of `key` (the access is recorded).  An absent key raises KeyError, or returns `default`
        when one is given; either way the key is recorded in defaulted_params (a value the ledger never saw; a caught
        KeyError would otherwise hide a fallback)."""
        key = str(key)
        if key not in self._params:
            self._default(key)
            if default is _MISSING:
                raise KeyError(f"case {self.case_id} has no parameter {key!r}")
            return default
        self._accessed.add(key)
        return self._params[key]["value"]

    def unit(self, key: str):
        return self._params[key].get("unit")

    def ledger_id(self, key: str) -> str:
        return self._params[key]["ledger_id"]

    @property
    def accessed_params(self) -> tuple:
        return tuple(sorted(self._accessed))

    @property
    def defaulted_params(self) -> tuple:
        """Sorted keys for which param(key, default) returned the default (the key is not a case parameter) or that
        were asked for while absent (has_param, param_keys / case membership, param(key) before its KeyError), and
        'case.carriers.coupling[<id>].params:<name>' for a coupling unit's params.get(name, default), `name in params`
        or params[name] on a missing name."""
        return tuple(sorted(self._defaulted))

    # ------------------------------------------------------------------ derive / export
    def _to_dict(self) -> dict:
        """Trusted only (the job driver's case_out.json, derive): the plain JSON-compatible document, parameter
        records included (S9 harden round 7, SEC-1: not part of the candidate-facing view)."""
        return _thaw(self._doc)

    def _param_records(self) -> tuple:
        """Trusted only (CouplingSpec): the frozen parameter records, read without a record."""
        return tuple(self._doc.get(_RECORDS, ()))

    def derive(self, *, case_id: str, carriers: Mapping | None = None, params=None, **fields) -> "ResolvedCase":
        """A new ResolvedCase (kind 'derived', derived_from this case) with the given case_id and, when given, new
        carriers, parameter records or document fields; parameters not given are this case's."""
        d = self._to_dict()
        d["case_id"] = case_id
        d["kind"] = "derived"
        d["derived_from"] = self.case_id
        if carriers is not None:
            d["carriers"] = _thaw(carriers)
        if params is not None:
            d["params"] = _thaw(params)
        d.update(_thaw(fields))
        return ResolvedCase(d)

    def __repr__(self) -> str:
        return f"ResolvedCase({self.case_id!r}, carriers={sorted(self.carriers)}, params={len(self._params)})"
