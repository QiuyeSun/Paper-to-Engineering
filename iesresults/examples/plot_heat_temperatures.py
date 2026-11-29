"""Supply and return temperature along the nodes of the heat (or cold) network, from an IES-Results v1 package.

    python iesresults/examples/plot_heat_temperatures.py runs/abc1_pkg [--carrier heat|cold] [--time-index 0]

Reads nodes.csv (node order) and results_nodes.csv (Ts, Tr).  Undefined temperatures (flag pruned / stagnant) are
drawn as gaps and counted in the title; a node without a row, or a NaN without a flag, stops the script (exit 3).
"""
from __future__ import annotations

import math

from _common import (first_step, open_package, ordered_nodes, output_path, parser, provenance, run, series_for,
                     values_by_element)


def main(argv=None) -> int:
    ap = parser("supply / return temperature along the nodes")
    ap.add_argument("--carrier", default="heat", choices=["heat", "cold"])
    a = ap.parse_args(argv)
    pkg = open_package(a.package)
    ti = first_step(pkg) if a.time_index is None else a.time_index
    nodes = ordered_nodes(pkg, a.carrier)
    ts_vals = values_by_element(pkg, "results_nodes", "Ts", a.carrier, ti)
    tr_vals = values_by_element(pkg, "results_nodes", "Tr", a.carrier, ti)
    ts = series_for(nodes, ts_vals, "Ts")
    tr = series_for(nodes, tr_vals, "Tr")
    gaps = sum(1 for v in ts if not math.isfinite(v))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x = list(range(1, len(nodes) + 1))
    fig, ax = plt.subplots(figsize=(8.0, 3.6), constrained_layout=True)
    ax.plot(x, ts, "-", color="0.1", lw=1.0, marker="o", ms=2.5, label="supply Ts")
    ax.plot(x, tr, "--", color="0.45", lw=1.0, marker="s", ms=2.5, label="return Tr")
    step = max(1, len(nodes) // 16)
    ax.set_xticks(x[::step])
    ax.set_xticklabels([n["element_id"] for n in nodes][::step], rotation=90, fontsize=7)
    ax.set_xlabel(f"{a.carrier} node")
    ax.set_ylabel("temperature (degC)")
    ax.legend(frameon=False, fontsize=8, loc="best")
    ax.set_title(f"{a.carrier} network, time_index {ti}" + (f" ({gaps} undefined nodes)" if gaps else ""), fontsize=9)
    fig.text(0.01, 0.0, provenance(pkg, ti), fontsize=6, color="0.4", va="bottom")
    out = output_path(pkg, a.out, f"{a.carrier}_temperature_t{ti}")
    fig.savefig(out, dpi=150)
    print(out)
    return 0


if __name__ == "__main__":
    run(main)
