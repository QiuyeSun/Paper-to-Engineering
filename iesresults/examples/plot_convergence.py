"""Convergence record of a run from an IES-Results v1 package.

    python iesresults/examples/plot_convergence.py runs/series_pkg [--out fig.png] [--history] [--time-index K]

Default: iterations per carrier and the final residual norms (convergence.csv), over the steps of a series (a curve per
carrier) or as bars for a single operating point.  ``--history``: residual versus iteration of every solver call of one
step (convergence_history.csv, written by ``iesresults export --history``): electric mismatch_inf, gas residual_norm,
heat / cold dq_inf, one curve per stage.  Exit status 3 when the records are missing (e.g. --history on a package
exported without --history).
"""
from __future__ import annotations

import math

from _common import open_package, output_path, parser, provenance, run

ITER_Q = {"electric": "iterations", "gas": "iterations", "heat": "outer_iterations", "cold": "outer_iterations"}
RESID_Q = {"electric": "max_mismatch", "gas": "residual_balance_max", "heat": "residual_continuity_max",
           "cold": "residual_continuity_max"}


HIST_Q = {"electric": ("mismatch_inf", "p.u."), "gas": ("residual_norm", "-"), "heat": ("dq_inf", "kg/s"),
          "cold": ("dq_inf", "kg/s")}


def plot_history(pkg, a) -> int:
    from _common import MissingQuantity, first_step
    ti = a.time_index if a.time_index is not None else first_step(pkg)
    rows = [r for r in pkg.iter_rows("convergence_history") if r["time_index"] == ti]
    if not rows:
        h = pkg.manifest.get("history") or {}
        raise MissingQuantity(f"{pkg.path.name}: no convergence_history rows at time_index {ti} (history captured: "
                              f"{h.get('captured')}; export with --history)")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    carriers = [c for c in ("electric", "gas", "heat", "cold") if any(r["carrier"] == c for r in rows)]
    fig, axs = plt.subplots(1, len(carriers), figsize=(3.0 * len(carriers), 3.0), constrained_layout=True, squeeze=False)
    for ax, c in zip(axs[0], carriers):
        q, unit = HIST_Q[c]
        for st in sorted({r["stage"] for r in rows if r["carrier"] == c}):
            pts = sorted((r["iteration"], r["value"]) for r in rows
                         if r["carrier"] == c and r["stage"] == st and r["quantity"] == q)
            if pts:
                ax.semilogy([p[0] for p in pts], [max(p[1], 1e-18) for p in pts], marker="o", ms=3, lw=1.2,
                            color="0.2" if st == 1 else "0.6", label=f"stage {st}")
        ax.set_title(f"{c}: {q}", fontsize=9)
        ax.set_xlabel("iteration")
        ax.set_ylabel(unit)
        from matplotlib.ticker import MaxNLocator
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        if len({r['stage'] for r in rows if r['carrier'] == c}) > 1:
            ax.legend(frameon=False, fontsize=6)
    fig.text(0.01, 0.0, provenance(pkg, ti), fontsize=6, color="0.4", va="bottom")
    out = output_path(pkg, a.out, f"convergence_history_t{ti}")
    fig.savefig(out, dpi=150)
    print(out)
    return 0


def main(argv=None) -> int:
    ap = parser("convergence record")
    ap.add_argument("--history", action="store_true", help="residual vs iteration of one step (convergence_history)")
    a = ap.parse_args(argv)
    pkg = open_package(a.package)
    if a.history:
        return plot_history(pkg, a)
    rows = pkg.require("convergence", "converged")
    steps = sorted({r["time_index"] for r in rows})
    carriers = [c for c in ("electric", "gas", "heat", "cold") if any(r["carrier"] == c for r in rows)]
    its, res = {}, {}
    for c in carriers:
        it = {r["time_index"]: r["value"] for r in pkg.require("convergence", ITER_Q[c], carrier=c)}
        its[c] = [it.get(t, math.nan) for t in steps]
        rq = [r for r in pkg.rows("convergence", quantity=RESID_Q[c], carrier=c)]
        if rq:
            d = {r["time_index"]: r["value"] for r in rq}
            res[c] = [d.get(t, math.nan) for t in steps]
    conv = {r["time_index"]: r["value"] for r in rows if r["carrier"] == "system"}
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    styles = {"electric": ("0.1", "-", "o"), "gas": ("0.35", "--", "s"), "heat": ("0.55", "-.", "^"),
              "cold": ("0.7", ":", "v")}
    fig, ax = plt.subplots(1, 2, figsize=(9.0, 3.4), constrained_layout=True)
    if len(steps) > 1:
        for c in carriers:
            col, ls, mk = styles[c]
            ax[0].plot(steps, its[c], ls=ls, color=col, marker=mk, ms=3, label=f"{c} ({ITER_Q[c]})")
            if c in res:
                ax[1].semilogy(steps, [max(v, 1e-18) for v in res[c]], ls=ls, color=col, marker=mk, ms=3,
                               label=f"{c} {RESID_Q[c]}")
        bad = [t for t in steps if conv.get(t, 1.0) != 1.0]
        for t in bad:
            ax[0].axvline(t, color="0.8", lw=4, zorder=0)
        from matplotlib.ticker import MaxNLocator
        for k in (0, 1):
            ax[k].set_xlabel("time_index")
            ax[k].xaxis.set_major_locator(MaxNLocator(integer=True))
    else:
        x = list(range(len(carriers)))
        ax[0].bar(x, [its[c][0] for c in carriers], color="0.4")
        ax[0].set_xticks(x)
        ax[0].set_xticklabels(carriers)
        rc = [c for c in carriers if c in res]
        ax[1].bar(range(len(rc)), [max(res[c][0], 1e-18) for c in rc], color="0.6", log=True)
        ax[1].set_xticks(range(len(rc)))
        ax[1].set_xticklabels([f"{c}\n{RESID_Q[c]}" for c in rc], fontsize=7)
    ax[0].set_ylabel("iterations")
    ax[1].set_ylabel("final residual (own unit per carrier)")
    if len(steps) > 1:
        ax[0].legend(frameon=False, fontsize=7)
        ax[1].legend(frameon=False, fontsize=7)
    fig.text(0.01, 0.0, provenance(pkg), fontsize=6, color="0.4", va="bottom")
    out = output_path(pkg, a.out, "convergence")
    fig.savefig(out, dpi=150)
    print(out)
    return 0


if __name__ == "__main__":
    run(main)
