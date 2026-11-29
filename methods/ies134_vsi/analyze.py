#!/usr/bin/env python3
"""Local analysis of the IES134 VSI applicability runs: tables (markdown/CSV) and figures.

Usage: python analyze.py <out_dir>   (expects in <out_dir>/data: final_summary.json, indices_numpy_final.csv,
       indices_octave.csv, cpf_results.json, sens.json, structure_counts.json)
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

OUT = Path(sys.argv[1])
D = OUT / "data"
FIG = OUT / "figs"
FIG.mkdir(exist_ok=True)

rows = json.loads((D / "final_summary.json").read_text(encoding="utf-8"))["rows"]
by = {r["job"]: r for r in rows}
oct_rows = {r["job"]: r for r in csv.DictReader((D / "indices_octave.csv").open(encoding="utf-8"))}
np_rows = {r["job"]: r for r in csv.DictReader((D / "indices_numpy_final.csv").open(encoding="utf-8"))}
cpf = json.loads((D / "cpf_results.json").read_text(encoding="utf-8"))
sens = json.loads((D / "sens.json").read_text(encoding="utf-8"))

plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3, "figure.dpi": 130})
COL = {"A": "#1f4e79", "B": "#7f7f7f", "E": "#2e7d32", "E3": "#c62828", "E3c": "#ef6c00",
       "C": "#6a1b9a", "Cc": "#00838f", "D2": "#8d6e63", "D3": "#c62828", "D3c": "#ef6c00", "G": "#9e9d24"}
LBL = {"A": "(a) all electric loads x k", "B": "(b) lateral N55 loads x k",
       "E": "(e) all carriers x k (legacy control)", "E3": "(e3) all carriers, DC-EBM uncapped",
       "E3c": "(e3c) all carriers, DC-EBM capped 4.2 MW", "C": "(c) heat x k (legacy)",
       "Cc": "(c') cold x k (legacy)", "D2": "(d2) heat x k, EB 90 % local", "D3": "(d3) heat x k, DC-EBM uncapped",
       "D3c": "(d3c) heat x k, DC-EBM capped", "G": "gas x k (legacy)"}


def group(g, need_success=True):
    rs = [r for r in rows if r["group"] == g and (r.get("e_success") == 1 or not need_success)]
    if g in ("A", "E", "C", "Cc", "D2", "D3", "D3c", "E3", "E3c", "G"):
        b = dict(by["base"]); b["group"] = g; b["lam"] = 1.0
        if not any(abs(r["lam"] - 1.0) < 1e-9 for r in rs):
            rs.append(b)
    if g == "B":
        b = dict(by["base"]); b["lam"] = 1.0; rs.append(b)
    return sorted(rs, key=lambda r: r["lam"])


def fnum(x, nd=4):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "–"
    return f"{x:.{nd}f}"


# ---------------------------------------------------------------- agreement numpy vs MATPOWER
agree = []
keys = [("smin_J_dV", "smin_J_dV"), ("smin_J_VdV", "smin_J_VdV"), ("smin_Jr_dV", "smin_Jr_dV"),
        ("smin_Jr_VdV", "smin_Jr_VdV"), ("smin_JR0_dV", "smin_JR0_dV"), ("smin_JR0_VdV", "smin_JR0_VdV"),
        ("smin_JR_cold_dV", "smin_JR_cold_dV"), ("smin_JR_heatEBM_dV", "smin_JR_heatEBM_dV"),
        ("smin_JR_all_dV", "smin_JR_all_dV"), ("smin_JR_ebloc_dV", "smin_JR_ebloc_dV")]
for kn, ko in keys:
    rel = []
    for j, o in oct_rows.items():
        if j in np_rows and np_rows[j].get(kn) not in (None, ""):
            a, b = float(np_rows[j][kn]), float(o[ko])
            rel.append(abs(a - b) / abs(b))
    agree.append({"index": kn, "n_points": len(rel), "max_rel_diff": max(rel) if rel else np.nan,
                  "median_rel_diff": float(np.median(rel)) if rel else np.nan})
order_ok = all(o["order_ok"] == "1" for o in oct_rows.values())
cons = {k: max(float(r[k]) for r in np_rows.values() if r.get(k) not in (None, ""))
        for k in ("Jr_generic_relerr_dV", "JR0_closed_relerr_dV", "det_identity_err_dV",
                  "Jr_generic_relerr_VdV", "JR0_closed_relerr_VdV")}
json.dump({"agreement": agree, "order_ok": order_ok, "consistency_max": cons},
          open(OUT / "agreement_numpy_vs_matpower.json", "w", encoding="utf-8"), indent=1, default=float)

# ---------------------------------------------------------------- R1 index table
b = by["base"]
r1 = {k: b.get(k) for k in b if k.startswith("smin")}
json.dump(r1, open(OUT / "r1_indices.json", "w", encoding="utf-8"), indent=1, default=float)

# ---------------------------------------------------------------- ramp CSV
cols = ["job", "group", "lam", "e_success", "Vmin", "Vmin_bus", "V105", "P_slack", "Q_slack", "Q_bus19",
        "Q_bus111", "P_bus111", "Pd_bus79", "Pd_bus98", "Pd_tot", "n_overload", "max_loading",
        "max_loading_branch", "P_loss", "heat_ok", "cold_ok", "gas_ok", "gas_complex_P", "HS1", "TsH_min",
        "CCHP_E", "CCHP_C", "CCHP_G", "GS1", "gas_Pmin", "P_EB_spec", "smin_J_dV", "smin_J_VdV", "smin_Jr_dV",
        "smin_Jr_VdV", "smin_JR0_dV", "smin_JR0_VdV", "smin_JR_cold_dV", "smin_JR_heatEBM_dV",
        "smin_JR_all_dV", "smin_JR_ebloc_dV", "Jr_vec_top5_bus", "Jr_vec_top5_w", "mismatch_pu"]
with (OUT / "ramp_points.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(cols)
    for r in sorted(rows, key=lambda r: (r["group"], r["lam"])):
        if r["group"].startswith("FD"):
            continue
        w.writerow([r.get(c) if not isinstance(r.get(c), float) else round(r.get(c), 8) for c in cols])

# ---------------------------------------------------------------- figure 1: electric ramps
nose = {(c["dir"], c["qset"]): c["k_nose"] for c in cpf}
fig, ax = plt.subplots(1, 4, figsize=(13.5, 3.5))
for g in ("A", "E", "E3", "E3c", "B"):
    rs = group(g)
    if len(rs) < 2:
        continue
    k = [r["lam"] for r in rs]
    ax[0].plot(k, [r["Vmin"] for r in rs], "o-", ms=2.5, color=COL[g], label=LBL[g])
    ax[1].plot(k, [r.get("smin_Jr_dV") for r in rs], "o-", ms=2.5, color=COL[g])
    ax[2].plot(k, [r.get("smin_JR0_dV") for r in rs], "o-", ms=2.5, color=COL[g])
    ax[3].plot(k, [r.get("n_overload") for r in rs], "o-", ms=2.5, color=COL[g])
    kn = nose.get((g, "none"))
    if kn and np.isfinite(kn):
        for a_ in ax[:3]:
            a_.axvline(kn, color=COL[g], lw=0.7, ls=":")
ax[0].axhline(0.9, color="k", lw=0.8, ls="--")
ax[0].set_ylabel("min |V| (p.u.)"); ax[1].set_ylabel(r"$\sigma_{min}(J_r)$  (QV Schur complement)")
ax[2].set_ylabel(r"$\sigma_{min}(J_{R0})$  (load-only $M_{P\to Q}$)")
ax[3].set_ylabel("branches above Table B1 rating (of 111)")
for a_ in ax:
    a_.set_xlabel("load factor k"); a_.set_xlim(0.9, 14)
ax[0].legend(fontsize=6.3, loc="lower left")
fig.suptitle("Derived ramps on IES134 solved by the legacy engine (points = runpf success); dotted = MATPOWER CPF nose (no Q limits)", fontsize=8.5)
fig.tight_layout(); fig.savefig(FIG / "fig1_electric_ramps.png"); plt.close(fig)

# ---------------------------------------------------------------- figure 2: heat ramps reach the grid?
fig, ax = plt.subplots(1, 4, figsize=(13.5, 3.4))
for g in ("C", "D2", "D3", "D3c"):
    rs = group(g)
    k = [r["lam"] for r in rs]
    ax[0].plot(k, [r["Vmin"] for r in rs], "o-", ms=3, color=COL[g], label=LBL[g])
    ax[1].plot(k, [r.get("smin_Jr_dV") for r in rs], "o-", ms=3, color=COL[g])
    ax[2].plot(k, [r.get("smin_JR0_dV") for r in rs], "o-", ms=3, color=COL[g])
    ax[3].plot(k, [r["Pd_tot"] - by["base"]["Pd_tot"] for r in rs], "o-", ms=3, color=COL[g])
ax[3].axvline(1 + 4.2 * 0.95 / 38.58, color=COL["D3c"], ls=":", lw=0.8)
ax[3].text(1.15, 60, "EB capacity 2.8+1.4 MW\nreached at k_H = 1.10", fontsize=7, color=COL["D3c"])
ax[0].set_ylabel("min |V| (p.u.)"); ax[1].set_ylabel(r"$\sigma_{min}(J_r)$"); ax[2].set_ylabel(r"$\sigma_{min}(J_{R0})$")
ax[3].set_ylabel("extra electric load (MW)")
for a_ in ax:
    a_.set_xlabel("heat-load factor k_H")
ax[0].legend(fontsize=6.3)
fig.suptitle("Heat-load ramps: legacy control (c) leaves the electric state bitwise unchanged; EB set points (d2) or the derived control DC-EBM (d3, d3c) couple heat to the grid", fontsize=8)
fig.tight_layout(); fig.savefig(FIG / "fig2_heat_ramps.png"); plt.close(fig)

# ---------------------------------------------------------------- figure 3: J_R ablation
fig, ax = plt.subplots(1, 2, figsize=(10, 3.4))
names = [("smin_Jr_dV", r"$J_r$"), ("smin_JR0_dV", r"$J_R$(a) load only"), ("smin_JR_cold_dV", r"$J_R$(b) +cold/CCHP"),
         ("smin_JR_heatEBM_dV", r"$J_R$(c) +heat via EB"), ("smin_JR_all_dV", r"$J_R$(d) all")]
vals = [b.get(k) for k, _ in names]
ax[0].bar(range(len(vals)), vals, color=["#455a64", "#1f4e79", "#00838f", "#c62828", "#6d4c41"])
ax[0].set_xticks(range(len(vals))); ax[0].set_xticklabels([n for _, n in names], rotation=20, fontsize=7)
ax[0].set_title("R1 point (abc=1); (c),(d) valid only under DC-EBM", fontsize=8)
for i, v in enumerate(vals):
    ax[0].text(i, v, f"{v:.4f}", ha="center", va="bottom", fontsize=7)
k_sat = 1 + 4.2 * 0.95 / 38.58
for g, key, lab, ls in (("E", "smin_JR0_dV", "E legacy: J_R(a) load only", "-"),
                        ("E", "smin_JR_cold_dV", "E legacy: J_R(b) +cold (applicable)", "-"),
                        ("E3", "smin_JR_all_dV", "E3 DC-EBM uncapped: J_R(d) (applicable)", "--"),
                        ("E3c", "applicable", "E3c DC-EBM capped: applicable J_R", "-.")):
    rs = group(g)
    k = [r["lam"] for r in rs]
    if key == "applicable":
        y = [r.get("smin_JR_all_dV") if r["lam"] <= k_sat + 1e-9 else r.get("smin_JR_cold_dV") for r in rs]
    else:
        y = [r.get(key) for r in rs]
    ax[1].plot(k, y, ls, marker="o", ms=2, label=lab, color={"E": "#1f4e79", "E3": "#c62828", "E3c": "#ef6c00"}[g] if key != "smin_JR0_dV" else "#90a4ae")
ax[1].axvline(k_sat, color="#ef6c00", lw=0.7, ls=":")
ax[1].set_xlabel("load factor k"); ax[1].set_ylabel(r"$\sigma_{min}$")
ax[1].legend(fontsize=6); ax[1].set_title("ablation along all-carrier ramps", fontsize=8)
fig.tight_layout(); fig.savefig(FIG / "fig3_JR_ablation.png"); plt.close(fig)

# ---------------------------------------------------------------- figure 4: cold ramp (the only legacy path)
rs = group("Cc")
k = [r["lam"] for r in rs]
fig, ax = plt.subplots(1, 3, figsize=(11, 3.2))
ax[0].plot(k, [r["CCHP_E"] for r in rs], "o-", color=COL["Cc"]); ax[0].axhline(20, color="k", ls="--", lw=0.8)
ax[0].set_ylabel("CCHP electric output (MW)"); ax[0].text(k[0], 20.3, "configured CCHP capacity 20 MW", fontsize=7)
ax[1].plot(k, [r["P_slack"] for r in rs], "o-", color=COL["Cc"]); ax[1].set_ylabel("DS slack P (MW)")
ax[2].plot(k, [(r["Vmin"] - by["base"]["Vmin"]) * 1e3 for r in rs], "o-", color=COL["Cc"], label="min V change (1e-3 p.u.)")
ax[2].plot(k, [(r.get("smin_Jr_dV") - by["base"]["smin_Jr_dV"]) * 1e3 for r in rs], "s-", color="#455a64", label=r"$\Delta\sigma_{min}(J_r)$ x1e3")
ax[2].legend(fontsize=7)
for a in ax:
    a.set_xlabel("cold-load factor k_C")
fig.suptitle("Cold-load ramp: the only legacy cross-carrier path into the grid (CCHP = cold slack -> P at PV bus 111)", fontsize=8.5)
fig.tight_layout(); fig.savefig(FIG / "fig4_cold_ramp.png"); plt.close(fig)

# ---------------------------------------------------------------- markdown tables
md = []
md.append("### Agreement numpy (polar) vs MATPOWER makeJac (Octave)\n")
md.append("| index | points | max rel. diff | median rel. diff |\n|---|---|---|---|")
for a in agree:
    md.append(f"| {a['index']} | {a['n_points']} | {a['max_rel_diff']:.2e} | {a['median_rel_diff']:.2e} |")
md.append(f"\norder_ok (bus ordering identical) = {order_ok}; internal consistency max: " +
          ", ".join(f"{k} {v:.1e}" for k, v in cons.items()))


def ramp_table(g, extra_cols=()):
    out = [f"\n#### group {g}: {LBL.get(g, g)}\n",
           "| k | runpf | min V (bus) | P slack | Q19 | Q111 | overloads / max load | σ(J) | σ(J_r) | σ(J_r) V∂V | σ(J_R0) | σ(J_R cold) | σ(J_R heatEBM) | " + " | ".join(extra_cols) + " |",
           "|" + "---|" * (12 + len(extra_cols))]
    for r in group(g, need_success=False):
        out.append(f"| {r['lam']:.3g} | {r.get('e_success')} | {fnum(r.get('Vmin'))} ({r.get('Vmin_bus')}) | {fnum(r.get('P_slack'),2)} | "
                   f"{fnum(r.get('Q_bus19'),2)} | {fnum(r.get('Q_bus111'),2)} | {r.get('n_overload')} / {fnum(r.get('max_loading'),2)} | "
                   f"{fnum(r.get('smin_J_dV'),5)} | {fnum(r.get('smin_Jr_dV'),5)} | {fnum(r.get('smin_Jr_VdV'),5)} | {fnum(r.get('smin_JR0_dV'),5)} | "
                   f"{fnum(r.get('smin_JR_cold_dV'),5)} | {fnum(r.get('smin_JR_heatEBM_dV'),5)} | " +
                   " | ".join(str(r.get(c)) if not isinstance(r.get(c), float) else fnum(r.get(c), 3) for c in extra_cols) + " |")
    return out


for g, ex in (("A", ()), ("B", ()), ("E", ("CCHP_E", "gas_ok")), ("E3", ("P_EB_spec", "gas_ok")),
              ("E3c", ("P_EB_spec",)), ("C", ("HS1", "TsH_min")), ("Cc", ("CCHP_E", "CCHP_C")),
              ("D1", ("HS1", "heat_ok")), ("D2", ("HS1", "Pd_bus79", "Pd_bus98")), ("D3", ("HS1", "P_EB_spec")),
              ("D3c", ("HS1", "P_EB_spec")), ("G", ("gas_ok", "GS1"))):
    md.extend(ramp_table(g, ex))
md.append("\n### CPF (MATPOWER runcpf, electric part, derived analysis)\n")
md.append("| direction | Q limits | nose k | k at min V = 0.9 | min V at nose | events |\n|---|---|---|---|---|---|")
for c in cpf:
    ev = "; ".join(e.split(":")[0] for e in (c["events"] if isinstance(c["events"], list) else [c["events"]]))
    md.append(f"| {c['dir']} | {c['qset']} | {fnum(c['k_nose'],3)} | {fnum(c['k_V090'],3)} | {fnum(c['Vmin_at_nose'],3)} | {ev} |")
with (OUT / "cpf_summary.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["direction", "qset", "k_nose_or_termination", "k_at_minV_0.9", "minV_at_nose", "events"])
    for c in cpf:
        ev = c["events"] if isinstance(c["events"], list) else [c["events"]]
        w.writerow([c["dir"], c["qset"], c["k_nose"], c["k_V090"], c["Vmin_at_nose"], " | ".join(ev)])
with (OUT / "agreement_numpy_vs_matpower.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["index", "n_points", "max_rel_diff", "median_rel_diff"])
    for a in agree:
        w.writerow([a["index"], a["n_points"], a["max_rel_diff"], a["median_rel_diff"]])
print("wrote ramp_points.csv, cpf_summary.csv, agreement_numpy_vs_matpower.csv, figs/")
