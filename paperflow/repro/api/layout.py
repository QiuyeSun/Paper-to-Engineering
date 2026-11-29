"""Layout: the ordered blocks of a vector (unknowns x, or residual rows F).

    lay = Layout([Block("Va", 2, "rad", ("electric.Va[2]", "electric.Va[3]")), Block("Vm", 1, "pu")])
    lay.n, lay.names, lay.blocks, lay.units           # 3, ('electric.Va[2]', 'electric.Va[3]', 'Vm[0]'), ...
    x = lay.pack({"Va": [0.1, 0.2], "Vm": [1.0]})
    lay.unpack(x)["Va"]                               # array([0.1, 0.2])

Component names follow the canonical grammar '<carrier>.<field>[<element id>]' (api.state) whenever the variable is a
canonical state quantity; then the evaluator can map a trusted state into the layout without paper-specific code.
Other variables (e.g. a paper's own temperature differences) may use any name; paper packs map those.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from .errors import LayoutError

_BLOCK_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.'-]{0,39}$")


@dataclass(frozen=True)
class Block:
    name: str
    size: int
    unit: str
    names: tuple = ()

    def __post_init__(self):
        if not isinstance(self.name, str) or not _BLOCK_NAME.match(self.name):
            raise LayoutError(f"invalid block name {self.name!r}")
        if not isinstance(self.size, (int, np.integer)) or isinstance(self.size, bool) or self.size < 0:
            raise LayoutError(f"block {self.name}: size must be a non-negative integer")
        object.__setattr__(self, "size", int(self.size))
        object.__setattr__(self, "unit", str(self.unit))
        names = tuple(str(s) for s in (self.names or ()))
        if names and len(names) != self.size:
            raise LayoutError(f"block {self.name}: {len(names)} names for size {self.size}")
        object.__setattr__(self, "names", names or tuple(f"{self.name}[{i}]" for i in range(self.size)))

    def component_names(self) -> tuple:
        return self.names


class Layout:
    """Immutable ordered blocks; `names` are unique per component."""

    def __init__(self, blocks: Sequence):
        bl = []
        for b in blocks:
            if isinstance(b, Block):
                bl.append(b)
            elif isinstance(b, Mapping):
                bl.append(Block(b["name"], b["size"], b.get("unit", ""), tuple(b.get("names") or ())))
            else:
                bl.append(Block(*b))
        seen = set()
        for b in bl:
            if b.name in seen:
                raise LayoutError(f"duplicate block {b.name!r}")
            seen.add(b.name)
        self._blocks = tuple(bl)
        sl, start = {}, 0
        for b in bl:
            sl[b.name] = slice(start, start + b.size)
            start += b.size
        self._slices = sl
        self._n = start
        names = tuple(nm for b in bl for nm in b.component_names())
        if len(set(names)) != len(names):
            dup = sorted({nm for nm in names if names.count(nm) > 1})[:5]
            raise LayoutError(f"duplicate component names {dup}")
        self._names = names
        self._index = {nm: i for i, nm in enumerate(names)}

    # ------------------------------------------------------------------ properties
    @property
    def n(self) -> int:
        return self._n

    def __len__(self) -> int:
        return self._n

    @property
    def blocks(self) -> tuple:
        return self._blocks

    @property
    def block_names(self) -> tuple:
        return tuple(b.name for b in self._blocks)

    @property
    def names(self) -> tuple:
        return self._names

    @property
    def units(self) -> dict:
        return {b.name: b.unit for b in self._blocks}

    @property
    def slices(self) -> dict:
        return dict(self._slices)

    def slice(self, block: str) -> slice:
        try:
            return self._slices[block]
        except KeyError:
            raise LayoutError(f"no block {block!r}; blocks: {self.block_names}") from None

    def index(self, name: str) -> int:
        try:
            return self._index[name]
        except KeyError:
            raise LayoutError(f"no component {name!r}") from None

    def block_of(self, i: int) -> str:
        for b in self._blocks:
            s = self._slices[b.name]
            if s.start <= i < s.stop:
                return b.name
        raise LayoutError(f"index {i} outside the layout (n = {self._n})")

    # ------------------------------------------------------------------ pack / unpack
    def pack(self, parts: Mapping) -> np.ndarray:
        missing = [b.name for b in self._blocks if b.name not in parts]
        extra = sorted(set(parts) - set(self._slices))
        if missing or extra:
            raise LayoutError(f"pack: missing blocks {missing}, unknown blocks {extra}")
        x = np.empty(self._n, dtype=float)
        for b in self._blocks:
            v = np.asarray(parts[b.name], dtype=float).reshape(-1)
            if v.size != b.size:
                raise LayoutError(f"pack: block {b.name} has {v.size} values, expected {b.size}")
            x[self._slices[b.name]] = v
        return x

    def unpack(self, x) -> dict:
        v = np.asarray(x, dtype=float).reshape(-1)
        if v.size != self._n:
            raise LayoutError(f"unpack: vector of size {v.size}, layout size {self._n}")
        return {b.name: v[self._slices[b.name]].copy() for b in self._blocks}

    # ------------------------------------------------------------------ json
    def to_json(self) -> dict:
        return {"blocks": [{"name": b.name, "size": b.size, "unit": b.unit, "names": list(b.component_names())}
                           for b in self._blocks]}

    @classmethod
    def from_json(cls, d: Mapping) -> "Layout":
        return cls([Block(b["name"], b["size"], b.get("unit", ""), tuple(b.get("names") or ())) for b in d["blocks"]])

    def __eq__(self, other) -> bool:
        return isinstance(other, Layout) and self._blocks == other._blocks

    def __hash__(self) -> int:
        return hash(self._blocks)

    def __repr__(self) -> str:
        return "Layout(" + ", ".join(f"{b.name}:{b.size}[{b.unit}]" for b in self._blocks) + ")"
