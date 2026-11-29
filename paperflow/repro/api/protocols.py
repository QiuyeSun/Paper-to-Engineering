"""The four component protocols a candidate implements, and the harness-owned CarrierSolve / CouplingSpec.

One entry per component in methods/<paper_id>/method.yaml (ai4r-method/1), entry 'pkg.module:Class'; the driver
instantiates the class with no arguments (Formulation and CaseTransform: see below) and calls:

    IterationScheme().solve(prob: Problem, x0: ndarray, opts: SolveOpts, trace: Trace, la: Linalg) -> Outcome
    Formulation(case: ResolvedCase)  with attributes layout: Layout, eq_blocks: Layout, eq_refs: {block: card eq id}
        and methods residual(x) -> ndarray, jacobian(x) -> sparse/ndarray, x0(rule) -> ndarray,
        to_canonical(x) -> CanonicalState  [optional from_canonical(state) -> ndarray]
        It is solved by a library rule (trusted) or by a candidate IterationScheme, as the approved card says.
    Coordinator().solve(sub: {carrier: CarrierSolve}, coupling: CouplingSpec, opts: SolveOpts, trace: Trace) -> Outcome
        x0 is coupling.x0; iterates are the outer variables in coupling.layout; constants come from
        coupling.param(key) (the case value; logged) or coupling.params[key] (a read-only mapping; reads logged);
        every read that returns a default instead (param(key, d), params.get(key, d), a unit's params.get(name, d))
        and every question about an absent name (`key in coupling.params`, param(key) / params[key] before their
        KeyError, `name in unit['params']`) is recorded in outcome.json defaulted_params and fails the ledger tier
    CaseTransform().apply(case: ResolvedCase) -> (ResolvedCase, StateMap)   StateMap.back(state) -> CanonicalState
"""
from __future__ import annotations

import copy
from types import MappingProxyType
from typing import Any, Callable, Iterator, Mapping, Optional, Protocol, Tuple, runtime_checkable

import numpy as np

from .case import ParamsView, _freeze, _has, _note_default
from .errors import _Sealable
from .layout import Layout
from .state import CanonicalState


@runtime_checkable
class IterationScheme(Protocol):
    def solve(self, prob, x0, opts, trace, la) -> Any: ...


@runtime_checkable
class Formulation(Protocol):
    layout: Layout
    eq_blocks: Layout

    def residual(self, x) -> Any: ...

    def jacobian(self, x) -> Any: ...

    def x0(self, rule: str) -> Any: ...

    def to_canonical(self, x) -> CanonicalState: ...


@runtime_checkable
class Coordinator(Protocol):
    def solve(self, sub, coupling, opts, trace) -> Any: ...


@runtime_checkable
class StateMap(Protocol):
    def back(self, state: CanonicalState) -> CanonicalState: ...


@runtime_checkable
class CaseTransform(Protocol):
    def apply(self, case) -> Tuple[Any, StateMap]: ...


PROTOCOL_OF_KIND = {"iteration_scheme": IterationScheme, "formulation": Formulation, "coordinator": Coordinator,
                    "case_transform": CaseTransform}


class CarrierSolve(_Sealable):
    """A trusted single-carrier solve wrapped for coordinators: sub['heat']({unit: {'Phi_MW': ...}}) -> state.

    `fn(injections) -> CanonicalState` is built by the harness (paperflow.repro.problems.carrier_solve) over the
    iescore tight solves before the import blocker is installed.  Every call is counted and logged (a deep copy of the
    injections); Trace attaches the count as counter 'carrier:<name>:calls'."""

    def __init__(self, carrier: str, fn: Callable, *, max_log: int = 10000):
        self.carrier = str(carrier)
        self._fn = fn
        self._calls = 0
        self._log: list = []
        self._max_log = int(max_log)

    @property
    def counts(self) -> dict:
        return {"calls": self._calls}

    @property
    def calls(self) -> tuple:
        return tuple(self._log)

    def __call__(self, injections: Mapping) -> CanonicalState:
        self._calls += 1
        inj = {str(u): {str(f): float(v) for f, v in vals.items()} for u, vals in dict(injections).items()}
        if len(self._log) < self._max_log:
            self._log.append(copy.deepcopy(inj))
        st = self._fn(copy.deepcopy(inj))
        if not isinstance(st, CanonicalState):
            raise TypeError(f"carrier solve {self.carrier} returned {type(st).__name__}, not a CanonicalState")
        return st


_MISSING = object()


def _case_records(case) -> tuple:
    """Trusted: the parameter records of a ResolvedCase (_param_records, no record) or of a plain case document."""
    rec = getattr(case, "_param_records", None)
    return tuple(rec()) if callable(rec) else tuple(case.get("params", ()) or ())


def _case_has(case, key: str) -> bool:
    """Trusted: does the case give `key` (no record of an absent key; ResolvedCase._has, else has_param)."""
    peek = getattr(case, "_has", None)
    return bool(peek(key)) if callable(peek) else bool(case.has_param(key))


class CouplingParams(Mapping):
    """The coordinator's coupling parameters {canonical key: value}: a read-only mapping whose reads are logged.

    coupling.params[key] (and items()/values(), which read every key) records the key as accessed; a missing key
    is recorded as DEFAULTED and raises KeyError; get(key, default) on a missing key returns the default and records
    the key as DEFAULTED (a value the ledger never saw: the ledger tier L1 fails on it); `key in params` with the key
    absent is recorded as DEFAULTED too (the answer selects a fallback).  len() and iteration over the keys read no
    value and are not logged."""

    def __init__(self, data: Optional[Mapping], on_read: Callable, on_default: Callable):
        self._data = MappingProxyType(dict(data or {}))
        self._on_read = on_read
        self._on_default = on_default

    def __getitem__(self, key):
        if key not in self._data:
            self._on_default(str(key))
            raise KeyError(key)
        value = self._data[key]
        self._on_read(str(key))
        return value

    def get(self, key, default=None):
        if key in self._data:
            return self[key]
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

    def __repr__(self) -> str:
        return f"CouplingParams({sorted(self._data)})"


class CouplingSpec(_Sealable):
    """Coupling units of the case (read-only), the coordinator's outer-variable layout and start, and parameters.

        CouplingSpec(units, layout=None, x0=None, params=None, *, case=None)
        coupling.param(key[, default])   the case value of a coupling parameter (delegates to the ResolvedCase, else
                                         to params); an absent key is recorded as defaulted (returned default or
                                         KeyError)
        coupling.params[key]             read-only mapping {canonical key: value} (job.coupling.params; without it,
                                         the case's coupling[*] parameters); reads are logged, get(k, d) on a
                                         missing key records k as defaulted
        coupling.units[i]                read-only unit records; units[i]['params'] is a ParamsView: its reads are not
                                         logged (they mirror the ledgered coupling[<id>].* keys), get(name, d) on a
                                         missing name records 'coupling.units[<id>].params:<name>' as defaulted
        coupling.accessed_params / coupling.defaulted_params   sorted keys (the driver merges them into outcome.json)
    """

    def __init__(self, units, layout: Optional[Layout] = None, x0=None, params: Optional[Mapping] = None, *,
                 case=None):
        self._accessed: set = set()
        self._defaulted: set = set()
        self.units = tuple(self._unit_view(u) for u in units)
        self.layout = layout
        self.x0 = None if x0 is None else np.array(x0, dtype=float).reshape(-1)
        if self.x0 is not None:
            self.x0.setflags(write=False)
            if layout is not None and self.x0.size != layout.n:
                raise ValueError(f"coupling x0 of size {self.x0.size} for a layout of size {layout.n}")
        self.case = case
        if params is None and case is not None:
            params = {str(p["key"]): p["value"] for p in _case_records(case)
                      if str(p.get("key", "")).startswith("coupling[")}
        self.params = CouplingParams(params, self._accessed.add, self._default)

    def _default(self, key: str) -> None:
        self._defaulted.add(key)
        _note_default(key)

    def _unit_view(self, u) -> Mapping:
        """A read-only unit record (a copy: the caller's dicts are never shared) with params as a ParamsView."""
        d = dict(u)
        prm = d.get("params")
        out = {k: _freeze(copy.deepcopy(v)) for k, v in d.items() if k != "params"}
        if isinstance(prm, Mapping):
            prefix = f"coupling.units[{d.get('id')}].params:"
            out["params"] = ParamsView(_freeze(copy.deepcopy(dict(prm))), lambda k, p=prefix: self._default(p + k))
        elif "params" in d:
            out["params"] = prm
        return MappingProxyType(out)

    def param(self, key: str, default=_MISSING):
        """The value of a coupling parameter: the case's (ResolvedCase.param, logged there too) when the case has
        it, else job.coupling.params'; a missing key is recorded as defaulted (here and by the case) and raises
        KeyError, or returns `default` when one is given."""
        key = str(key)
        case = self.case
        if case is not None and _case_has(case, key):
            self._accessed.add(key)
            return case.param(key)
        if _has(self.params, key):
            return self.params[key]
        self._default(key)
        if case is not None:
            case.param(key, None)                     # recorded as defaulted by the case as well
        if default is _MISSING:
            raise KeyError(f"no coupling parameter {key!r}")
        return default

    @property
    def accessed_params(self) -> tuple:
        return tuple(sorted(self._accessed))

    @property
    def defaulted_params(self) -> tuple:
        return tuple(sorted(self._defaulted))

    def unit(self, uid: str) -> Mapping:
        for u in self.units:
            if str(u.get("id")) == str(uid):
                return u
        raise KeyError(f"no coupling unit {uid!r}")
