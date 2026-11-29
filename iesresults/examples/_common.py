"""Shared helpers of the example figures: they read ONLY an IES-Results v1 package directory (never an engine) and stop
with a clear message when a quantity they need is not in the package (no re-run, no guessing)."""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # repository root: the iesresults package

from iesresults import MissingQuantity, read_package  # noqa: E402,F401


def parser(desc: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=desc)
    ap.add_argument("package", help="IES-Results v1 package directory")
    ap.add_argument("--out", default=None, help="figure file (default: <package>_figures/<name>.png)")
    ap.add_argument("--time-index", type=int, default=None, help="time step (default: the first one)")
    return ap


def open_package(path):
    return read_package(path)


def first_step(pkg) -> int:
    first = (pkg.manifest.get("time") or {}).get("first") or {}
    if "time_index" not in first:
        raise MissingQuantity(f"{pkg.path}: the package has no time step")
    return int(first["time_index"])


def ordered_nodes(pkg, carrier: str) -> list:
    """Topology rows of one carrier's nodes in local_id order (the network's own node order)."""
    rows = [r for r in pkg.topology("nodes") if r["carrier"] == carrier]
    if not rows:
        raise MissingQuantity(f"{pkg.path.name}: no {carrier} nodes in nodes.csv")
    return sorted(rows, key=lambda r: int(r["local_id"]))


def values_by_element(pkg, table: str, quantity: str, carrier: str, time_index: int) -> dict:
    """{element_id: (value, flag)}; raises MissingQuantity when the quantity is absent at that step."""
    rows = pkg.require(table, quantity, carrier=carrier, time_index=time_index)
    return {r["element_id"]: (r["value"], r["flag"]) for r in rows}


def series_for(nodes: list, values: dict, what: str) -> list:
    """Values in node order; every node must have a row (a missing one is an error, a flagged NaN is a gap)."""
    out = []
    missing = [n["element_id"] for n in nodes if n["element_id"] not in values]
    if missing:
        raise MissingQuantity(f"{what}: no value for {len(missing)} nodes (e.g. {missing[:5]})")
    for n in nodes:
        v, flag = values[n["element_id"]]
        if not math.isfinite(v) and not flag:
            raise MissingQuantity(f"{what}: non-finite value without a flag at {n['element_id']}")
        out.append(v)
    return out


def output_path(pkg, out, name: str) -> Path:
    """--out, else <package>_figures/<name>.png next to the package (the package directory itself is not changed)."""
    p = Path(out) if out else pkg.path.parent / f"{pkg.path.name}_figures" / f"{name}.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def provenance(pkg, time_index=None) -> str:
    """Footnote text tying the figure to the package (run id and the sha256 of the result table)."""
    files = {f["path"]: f["sha256"][:12] for f in pkg.manifest.get("files", [])}
    rn = files.get("results_nodes.csv") or next((v for k, v in files.items() if k.startswith("results_nodes/")), "?")
    t = "" if time_index is None else f", time_index {time_index}"
    return f"{pkg.run.get('case_name', '')} | run {pkg.run_id}{t} | results_nodes sha256 {rn}"


def run(main):
    try:
        sys.exit(main())
    except MissingQuantity as exc:
        print(f"MISSING QUANTITY: {exc}", file=sys.stderr)
        sys.exit(3)
