"""Bus voltage profile (magnitude and angle along the buses) from an IES-Results v1 package.

    python iesresults/examples/plot_bus_voltage.py runs/abc1_pkg [--time-index 0] [--out fig.png]

Reads nodes.csv (bus order and the Vmin / Vmax limits) and results_nodes.csv (Vm, Va); nothing else.  Exit status 3
when the package lacks a quantity (e.g. a package exported with a declared subset without Vm).
"""
from __future__ import annotations

from _common import (first_step, open_package, ordered_nodes, output_path, parser, provenance, run, series_for,
                     values_by_element)


def main(argv=None) -> int:
    a = parser("bus voltage profile").parse_args(argv)
    pkg = open_package(a.package)
    ti = first_step(pkg) if a.time_index is None else a.time_index
    buses = ordered_nodes(pkg, "electric")
    vm = series_for(buses, values_by_element(pkg, "results_nodes", "Vm", "electric", ti), "Vm")
    va = series_for(buses, values_by_element(pkg, "results_nodes", "Va", "electric", ti), "Va")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x = list(range(1, len(buses) + 1))
    fig, ax = plt.subplots(2, 1, figsize=(8.0, 4.8), sharex=True, constrained_layout=True)
    ax[0].plot(x, vm, "-", color="0.15", lw=1.0, marker=".", ms=3)
    lo = [b["Vmin_pu"] for b in buses if b.get("Vmin_pu") not in ("", None)]
    hi = [b["Vmax_pu"] for b in buses if b.get("Vmax_pu") not in ("", None)]
    if lo and hi and len(set(lo)) == 1 and len(set(hi)) == 1:
        for v in (lo[0], hi[0]):
            ax[0].axhline(v, color="0.5", lw=0.8, ls="--")
    ax[0].set_ylabel("Vm (p.u.)")
    ax[1].plot(x, va, "-", color="0.15", lw=1.0, marker=".", ms=3)
    ax[1].set_ylabel("Va (deg)")
    step = max(1, len(buses) // 14)
    ax[1].set_xticks(x[::step])
    ax[1].set_xticklabels([b["element_id"] for b in buses][::step], rotation=90, fontsize=7)
    ax[1].set_xlabel("bus")
    fig.text(0.01, 0.0, provenance(pkg, ti), fontsize=6, color="0.4", va="bottom")
    out = output_path(pkg, a.out, f"bus_voltage_t{ti}")
    fig.savefig(out, dpi=150)
    print(out)
    return 0


if __name__ == "__main__":
    run(main)
