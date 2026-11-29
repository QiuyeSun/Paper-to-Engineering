"""SolveOpts (built by the harness from the approved card and ledger) and Outcome (returned by every component).

    opts = SolveOpts(tol=1e-8, max_iter=50, norm="inf", criterion="residual",
                     constants={"theta": 1/3}, choices={"min_alpha": 2**-10})
    Outcome(converged=True, x=x, iterations=4, stop_reason="tol", extra={...})

Stop rule: a criterion value v meets the rule when v <= tol (or v < tol when strict=True).  Criteria:
    residual       norm(F(x_k))
    step           norm(x_k - x_{k-1})            (never met at k = 0)
    gradient       norm(J(x_k)^T F(x_k))          (Levenberg-Marquardt papers)
    outer_change   norm(x_k - x_{k-1}) of a coordinator's outer variables
Constants and choices come only from the approved card and ledger, never from literals in candidate code.

Defaults (interface I1): opts.constant(name, default) and opts.choice(name, default) on a name the card does not give,
and opts.constants.get(name[, default]) / opts.choices.get(name[, default]) on a missing name, return the default and
record 'opts.constant:<name>' / 'opts.choice:<name>' in opts.defaulted_params.  The job driver writes them into
outcome.json defaulted_params next to the case and coupling keys, and the ledger tier L1 fails on them (a value that came
from candidate code, not from the card or ledger).  The record is shared by an opts and its copies
(dataclasses.replace); a SolveOpts built anew in a job still reaches outcome.json through the driver's default sink.
Absent names (S9 harden round 5, SEC-3) are recorded the same way whenever candidate code asks about them, because
the answer selects a fallback: `name in opts.constants` / `name in opts.choices` (and their keys()), and
opts.constant(name) / opts.choice(name) / opts.constants[name] with no default (recorded before the KeyError, so a
caught KeyError cannot hide the fallback).  Copies taken out of the API's sight (dict(opts.constants)) cannot be
recorded; the static scan's S2 rule DEFAULT_FALLBACK refuses them.  The plain-dict form of the options is private
(SolveOpts._to_json, S9 harden round 6, K6): candidate code has no use for it (dataclasses.replace copies an opts with
its record), and as a public method its copy could be aliased past the static scan (d = opts.to_json(); iterate d).
The trusted library reads its optional parameters with api.case._peek / _has (no record).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Iterator, Mapping

import numpy as np

from .case import _note_default

STOP_REASONS = ("tol", "max_iter", "diverged", "singular", "nonfinite")
NORMS = ("inf", "2", "1")
CRITERIA = ("residual", "step", "gradient", "outer_change")
_MISSING = object()


def vector_norm(v, norm: str = "inf") -> float:
    a = np.asarray(v, dtype=float).reshape(-1)
    if a.size == 0:
        return 0.0
    if norm == "inf":
        return float(np.max(np.abs(a)))
    if norm == "2":
        return float(np.sqrt(np.dot(a, a)))
    if norm == "1":
        return float(np.sum(np.abs(a)))
    raise ValueError(f"unknown norm {norm!r}; one of {NORMS}")


class _DefaultRecord:
    """The defaulted names of one SolveOpts, shared by its constants/choices views and its copies."""

    __slots__ = ("keys",)

    def __init__(self):
        self.keys: set = set()

    def add(self, key: str) -> None:
        self.keys.add(key)
        _note_default(key)


class OptsParams(Mapping):
    """SolveOpts.constants / SolveOpts.choices: a read-only mapping {name: value} (lists become tuples).

    get(name[, default]) on a missing name returns the default and records 'opts.constant:<name>' (constants) or
    'opts.choice:<name>' (choices) in the opts' defaulted_params; `name in m` with the name absent and m[name] on a
    missing name (before its KeyError) record it too.  Reads of present names, len(), iteration and items() are not
    recorded; copies are the view itself."""

    __slots__ = ("_data", "_kind", "_record")

    def __init__(self, data: Mapping, kind: str, record: _DefaultRecord):
        self._data = MappingProxyType(dict(data))
        self._kind = kind
        self._record = record

    def _absent(self, key) -> None:
        self._record.add(f"opts.{self._kind}:{key}")

    def __getitem__(self, key):
        if key not in self._data:
            self._absent(key)
            raise KeyError(key)
        return self._data[key]

    def get(self, key, default=None):
        if key in self._data:
            return self._data[key]
        self._absent(key)
        return default

    def __contains__(self, key) -> bool:
        if key in self._data:
            return True
        self._absent(key)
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
        return repr(dict(self._data))


def _frozen(m, kind: str, record: _DefaultRecord) -> OptsParams:
    if isinstance(m, OptsParams):
        return OptsParams(m._data, kind, record)
    if m is None:
        return OptsParams({}, kind, record)
    if not isinstance(m, Mapping):
        raise TypeError("constants and choices must be mappings")
    return OptsParams({str(k): (tuple(v) if isinstance(v, list) else v) for k, v in m.items()}, kind, record)


def _record_of(*maps) -> _DefaultRecord:
    for m in maps:
        if isinstance(m, OptsParams):
            return m._record
    return _DefaultRecord()


@dataclass(frozen=True)
class SolveOpts:
    tol: float
    max_iter: int
    norm: str = "inf"
    constants: Mapping = field(default_factory=dict)
    choices: Mapping = field(default_factory=dict)
    criterion: str = "residual"
    strict: bool = False

    def __post_init__(self):
        tol = float(self.tol)
        if not (tol > 0 and math.isfinite(tol)):
            raise ValueError(f"tol must be a positive finite number, got {self.tol!r}")
        object.__setattr__(self, "tol", tol)
        if isinstance(self.max_iter, bool) or int(self.max_iter) != self.max_iter or self.max_iter < 0:
            raise ValueError(f"max_iter must be a non-negative integer, got {self.max_iter!r}")
        object.__setattr__(self, "max_iter", int(self.max_iter))
        if self.norm not in NORMS:
            raise ValueError(f"norm must be one of {NORMS}, got {self.norm!r}")
        if self.criterion not in CRITERIA:
            raise ValueError(f"criterion must be one of {CRITERIA}, got {self.criterion!r}")
        object.__setattr__(self, "strict", bool(self.strict))
        record = _record_of(self.constants, self.choices)          # a copy (dataclasses.replace) keeps the record
        object.__setattr__(self, "constants", _frozen(self.constants, "constant", record))
        object.__setattr__(self, "choices", _frozen(self.choices, "choice", record))

    def constant(self, name: str, default: Any = _MISSING):
        """The card's constant `name`.  A missing name raises KeyError, or returns `default` when one is given; either
        way the name is recorded as 'opts.constant:<name>' in defaulted_params (the ledger tier L1 fails on it)."""
        data = self.constants._data
        if name in data:
            return data[name]
        self.constants._absent(name)
        if default is _MISSING:
            raise KeyError(f"constant {name!r} is not in the approved card (SolveOpts.constants)")
        return default

    def choice(self, name: str, default: Any = _MISSING):
        """The declared choice `name`.  A missing name raises KeyError, or returns `default` when one is given; either
        way the name is recorded as 'opts.choice:<name>' in defaulted_params (the ledger tier L1 fails on it)."""
        data = self.choices._data
        if name in data:
            return data[name]
        self.choices._absent(name)
        if default is _MISSING:
            raise KeyError(f"choice {name!r} is not declared (SolveOpts.choices)")
        return default

    @property
    def defaulted_params(self) -> tuple:
        """Sorted 'opts.constant:<name>' / 'opts.choice:<name>' entries for which a default was returned."""
        return tuple(sorted(self.constants._record.keys))

    def met(self, value: float) -> bool:
        """True when a criterion value meets the stop rule (NaN never does)."""
        v = float(value)
        return (v < self.tol) if self.strict else (v <= self.tol)

    def _to_json(self) -> dict:
        return {"tol": self.tol, "max_iter": self.max_iter, "norm": self.norm, "criterion": self.criterion,
                "strict": self.strict, "constants": {k: (list(v) if isinstance(v, tuple) else v)
                                                     for k, v in self.constants.items()},
                "choices": {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.choices.items()}}

    @classmethod
    def from_json(cls, d: Mapping) -> "SolveOpts":
        return cls(tol=d["tol"], max_iter=d["max_iter"], norm=d.get("norm", "inf"),
                   constants=d.get("constants") or {}, choices=d.get("choices") or {},
                   criterion=d.get("criterion", "residual"), strict=d.get("strict", False))


@dataclass
class Outcome:
    converged: bool
    x: Any
    iterations: int
    stop_reason: str
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.stop_reason not in STOP_REASONS:
            raise ValueError(f"stop_reason must be one of {STOP_REASONS}, got {self.stop_reason!r}")
        if not isinstance(self.converged, (bool, np.bool_)):
            raise TypeError("converged must be a bool")
        self.converged = bool(self.converged)
        if isinstance(self.iterations, bool) or int(self.iterations) != self.iterations or self.iterations < 0:
            raise ValueError(f"iterations must be a non-negative integer, got {self.iterations!r}")
        self.iterations = int(self.iterations)
        self.x = np.array(self.x, dtype=float).reshape(-1)
        if self.converged and self.stop_reason != "tol":
            raise ValueError("converged=True requires stop_reason 'tol'")
        if not isinstance(self.extra, dict):
            raise TypeError("extra must be a dict")
