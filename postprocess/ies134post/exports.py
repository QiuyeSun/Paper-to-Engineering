"""Full-precision CSV exports with global N-labels, Table E1, and the results manifest."""
from __future__ import annotations

import csv
import json
import math
import platform
from pathlib import Path

import numpy as np

from .textio import write_text
from .workspace import sha256_file

FMT = "{:.17g}"


def _fmt(v):
    if isinstance(v, (float, np.floating)):
        return "nan" if math.isnan(v) else FMT.format(float(v))
    if isinstance(v, (np.integer,)):
        return str(int(v))
    return str(v)


def write_csv(path: Path, header: list, rows: list, comments: list | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        if comments:
            for c in comments:
                f.write(f"# {c}\n")
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([_fmt(x) for x in r])


def lab(labels, i):
    return labels[int(i) - 1]


# ----------------------------------------------------------------------------- network tables
def export_network_csvs(ws, out_dir: Path) -> dict:
    """Eight full-precision tables (E bus/branch, G node/pipe, H node/pipe, C node/pipe)."""
    L = ws.labels
    files = {}
    src = f"source workspace sha256={ws.sha256}"

    # electric bus
    rb = ws.mat("Results_E_bus")
    eb = np.asarray(ws["E_results"]["bus"], dtype=float)
    rows = [[int(rb[i, 0]), lab(L["ebus"], rb[i, 0]), int(eb[i, 1]), rb[i, 1], rb[i, 2], rb[i, 3], rb[i, 4],
             rb[i, 5], rb[i, 6]] for i in range(rb.shape[0])]
    p = out_dir / "E_bus.csv"
    write_csv(p, ["idx", "label", "mp_type", "Vm_pu", "Va_deg", "Pg_MW", "Qg_Mvar", "Pd_MW", "Qd_Mvar"], rows,
              [src, "Results_E_bus (MAIN.m L570-579) + MATPOWER bus type; Pg/Qg are per-bus sums written with '=' "
               "per generator, so co-located units (WT1+ES7 at N19, WT2+ES1 at N84, WT5+ES2 at N131) appear "
               "as one aggregated generator (DI-08). Pd at N134 (bus 110) is the 3 MW P2G load.",
               "Pd/Qd are the values used by the run: Qd = timeloadQ(abc=1,:) (sum 18.140 Mvar), not the Edata "
               "initial table (18.271) printed in the paper (DI-04)."])
    files["E_bus"] = p

    # electric branch
    rbr = ws.mat("Results_E_branch")
    ebr = np.asarray(ws["E_results"]["branch"], dtype=float)
    rows = []
    for i in range(rbr.shape[0]):
        f_, t_ = int(rbr[i, 1]), int(rbr[i, 2])
        rows.append([int(rbr[i, 0]), L["ebranch"][i], f_, t_, lab(L["ebus"], f_), lab(L["ebus"], t_),
                     ebr[i, 2], ebr[i, 3], ebr[i, 4], int(ebr[i, 10]), rbr[i, 3], rbr[i, 4], rbr[i, 5],
                     rbr[i, 6], rbr[i, 7], rbr[i, 8]])
    p = out_dir / "E_branch.csv"
    write_csv(p, ["idx", "label", "from_idx", "to_idx", "from_label", "to_label", "r_pu", "x_pu", "b_pu",
                  "status", "Pf_MW", "Qf_Mvar", "Pt_MW", "Qt_Mvar", "Ploss_MW", "Qloss_Mvar"], rows,
              [src, "Results_E_branch (MAIN.m L581-590): loss = |Pf+Pt| and |Qf+Qt|. The normally-open tie "
               "E112 (N37-N35) is not in the Demo network (DI-03). E107 endpoint is N79 in the Demo (DI-01)."])
    files["E_branch"] = p

    # gas node
    rgn = ws.mat("Results_G_node")
    rows = [[int(rgn[i, 0]), lab(L["gnode"], rgn[i, 0]), rgn[i, 1], rgn[i, 2], rgn[i, 3]] for i in range(rgn.shape[0])]
    p = out_dir / "G_node.csv"
    write_csv(p, ["idx", "label", "P_kPa", "supply_m3h", "load_m3h"], rows,
              [src, "Results_G_node (MAIN.m L596-600). supply: GS1 (N62, slack) = f_pipeG(1)+f_pipeG(103); GS2 "
               "N54 = 2000; P2G gas at N134. load includes CCHP gas at N64. GB gas would appear here but is "
               "not in the solve (DI-13; zero at abc=1). Pressure basis/Re caveats: DI-20/DI-21."])
    files["G_node"] = p

    # gas pipe
    rgp = ws.mat("Results_G_pipe")
    pg = ws.mat("pipeG")
    v, Re, lam = ws.col("v_G"), ws.col("Re"), ws.col("lambda_G")
    rows = []
    for i in range(rgp.shape[0]):
        f_, t_ = int(rgp[i, 1]), int(rgp[i, 2])
        rows.append([int(rgp[i, 0]), L["gpipe"][i], f_, t_, lab(L["gnode"], f_), lab(L["gnode"], t_),
                     pg[i, 3], pg[i, 4], rgp[i, 3], v[i], Re[i], lam[i]])
    p = out_dir / "G_pipe.csv"
    write_csv(p, ["idx", "label", "from_idx", "to_idx", "from_label", "to_label", "L_m", "D_mm", "flow_m3h",
                  "v_ms", "Re_legacy", "lambda"], rows,
              [src, "Results_G_pipe (MAIN.m L602-606) + legacy v_G/Re/lambda_G. A negative flow is opposite to the "
               "configured from->to direction. Re_legacy carries the extra density factor of DI-20."])
    files["G_pipe"] = p

    # heat node
    rhn = ws.mat("Results_H_node")
    tH = ws.col("type_H")
    rows = [[int(rhn[i, 0]), lab(L["hnode"], rhn[i, 0]), int(tH[i]), rhn[i, 1], rhn[i, 2], rhn[i, 3], rhn[i, 4]]
            for i in range(rhn.shape[0])]
    p = out_dir / "H_node.csv"
    write_csv(p, ["idx", "label", "type", "Ts_degC", "Tr_degC", "supply_MW", "load_MW"], rows,
              [src, "Results_H_node (MAIN.m L611-616). supply = supply_H + dis_power_H; HS1 (N62) by the nodal "
               "formula of MAIN.m L391, which omits the H104 supply-side loss (DI-11: physical 19.5242 vs 19.5065 MW)."])
    files["H_node"] = p

    # heat pipe
    rhp = ws.mat("Results_H_pipe")
    ph = ws.mat("pipeH")
    rows = []
    for i in range(rhp.shape[0]):
        f_, t_ = int(rhp[i, 1]), int(rhp[i, 2])
        rows.append([int(rhp[i, 0]), L["hpipe"][i], f_, t_, lab(L["hnode"], f_), lab(L["hnode"], t_),
                     ph[i, 3], ph[i, 4], ph[i, 5], rhp[i, 3], rhp[i, 4]])
    p = out_dir / "H_pipe.csv"
    write_csv(p, ["idx", "label", "from_idx", "to_idx", "from_label", "to_label", "L_m", "D_mm", "U_W_m2K",
                  "m_th", "Q_loss_legacy_MW_FAULTY"], rows,
              [src, "Results_H_pipe (MAIN.m L618-626). m_th negative = opposite to configured direction (H9).",
               "Q_loss_legacy_MW_FAULTY = MAIN.m L624 (|dTs|+|dTs|)*|m|*cp/3.6/1000: counts the supply drop twice, "
               "omits the return drop and uses mixed node temperatures (DI-09). Sum 1.2421 MW = the paper's "
               "'heat loss 1.242 MW'; the physical loss is 0.94594 MW (evaluator heat_pipe.csv)."])
    files["H_pipe"] = p

    # cold node
    rcn = ws.mat("Results_C_node")
    tC = ws.col("type_C")
    rows = [[int(rcn[i, 0]), lab(L["cnode"], rcn[i, 0]), int(tC[i]), rcn[i, 1], rcn[i, 2], rcn[i, 3], rcn[i, 4]]
            for i in range(rcn.shape[0])]
    p = out_dir / "C_node.csv"
    write_csv(p, ["idx", "label", "type", "Ts_degC", "Tr_degC", "supply_MW", "load_MW"], rows,
              [src, "Results_C_node (MAIN.m L631-636). Loads are time_cload(abc=1,:) = 1.803/1.739/1.530/2.907 MW, "
               "not the Cdata initial allocation 0.23/1.99/2.78/2.98 MW behind the paper's Fig. E1(d) (DI-05)."])
    files["C_node"] = p

    # cold pipe
    rcp = ws.mat("Results_C_pipe")
    pc = ws.mat("pipeC")
    rows = []
    for i in range(rcp.shape[0]):
        f_, t_ = int(rcp[i, 1]), int(rcp[i, 2])
        rows.append([int(rcp[i, 0]), L["cpipe"][i], f_, t_, lab(L["cnode"], f_), lab(L["cnode"], t_),
                     pc[i, 3], pc[i, 4], pc[i, 5], rcp[i, 3], rcp[i, 4]])
    p = out_dir / "C_pipe.csv"
    write_csv(p, ["idx", "label", "from_idx", "to_idx", "from_label", "to_label", "L_m", "D_mm", "U_W_m2K",
                  "m_th", "Q_loss_legacy_MW_SIGNLOST"], rows,
              [src, "Results_C_pipe (MAIN.m L638-646). Q_loss_legacy = MAIN.m L644 abs(dTs+abs(dTr))*m*cp/3.6/1000: "
               "an ambient cold *gain* shown with the sign removed (DI-10); sum 0.046401 MW."])
    files["C_pipe"] = p
    return files


def export_plotted_series(D: dict, out_dir: Path) -> dict:
    """The exact arrays each MAIN.m figure plots (after index removal / stacking assembly)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}

    def w(name, header, cols, xlabels=None):
        n = len(cols[0])
        rows = [[c[i] for c in cols] for i in range(n)]
        p = out_dir / name
        write_csv(p, header, rows)
        files[name] = p

    f1 = D["f1"]
    w("fig01_E1a_voltage_angle.csv", ["bus_idx", "V_pu", "Va_deg"], [f1["x"], f1["V"], f1["Va"]])
    f2 = D["f2"]
    w("fig02_bus_P_stacked.csv", ["bar", "bus_idx"] + f2["MW_legend"],
      [np.arange(1, 67), f2["kept_bus"]] + [f2["MW"][:, k] for k in range(9)])
    w("fig02_bus_Q_stacked.csv", ["bar", "bus_idx"] + f2["Mvar_legend"],
      [np.arange(1, 67), f2["kept_bus"]] + [f2["Mvar"][:, k] for k in range(4)])
    f3 = D["f3"]
    w("fig03_E2a_branch.csv", ["branch_idx", "x_inj", "x_loss", "P_from", "P_to", "P_loss", "Q_from", "Q_to", "Q_loss"],
      [np.arange(1, 112), f3["x_inj"], f3["x_loss"], f3["P_from"], f3["P_to"], f3["P_loss"], f3["Q_from"],
       f3["Q_to"], f3["Q_loss"]])
    w("fig04_E1b_gas_pressure.csv", ["node_idx", "P_kPa"], [D["f4"]["x"], D["f4"]["P"]])
    f5 = D["f5"]
    w("fig05_gas_stacked.csv", ["bar"] + f5["legend"], [np.arange(1, 55)] + [f5["Y"][:, k] for k in range(5)])
    w("fig06_E2b_gas_flow.csv", ["pipe_idx", "flow_m3h"], [np.arange(1, 104), D["f6"]["f"]])
    f7 = D["f7"]
    w("fig07_E1c_heat_T.csv", ["node_idx", "Ts", "Tr"], [f7["x"], f7["Ts"], f7["Tr"]])
    f8 = D["f8"]
    w("fig08_heat_stacked.csv", ["bar"] + f8["legend"], [np.arange(1, 56)] + [f8["Y"][:, k] for k in range(6)])
    f9 = D["f9"]
    w("fig09_E2c_heat_pipe.csv", ["pipe_idx", "x_flow", "x_loss", "m_th", "Q_loss_legacy_FAULTY"],
      [np.arange(1, 105), f9["x_f"], f9["x_l"], f9["m"], f9["loss"]])
    f10 = D["f10"]
    w("fig10_E1d_cold_T.csv", ["node_idx", "Ts", "Tr"], [f10["x"], f10["Ts"], f10["Tr"]])
    f11 = D["f11"]
    w("fig11_cold_stacked.csv", ["bar"] + f11["legend"], [np.arange(1, 6)] + [f11["Y"][:, k] for k in range(3)])
    f12 = D["f12"]
    w("fig12_E2d_cold_pipe.csv", ["pipe_idx", "x_flow", "x_loss", "m_th", "Q_loss_legacy_SIGNLOST"],
      [np.arange(1, 9), f12["x_f"], f12["x_l"], f12["m"], f12["loss"]])
    return files


# ----------------------------------------------------------------------------- Table E1
# Paper Table E1 (PDF p.32) as printed [P]. CCHP is printed "10(热)".
PAPER_TABLE_E1 = {
    "WT1": "26.20", "WT2": "0.44", "WT3": "0.41", "WT4": "0.54", "WT5": "1.03",
    "PV1": "0.372", "PV2": "0.272", "PV3": "0.308", "PV4": "0.157", "PV5": "0.061", "PV6": "0.197",
    "PV7": "0.149", "PV8": "0.118", "PV9": "0.019", "PV10": "0.194", "PV11": "0.482", "PV12": "0.141",
    "PV13": "0.096", "PV14": "0.059", "PV15": "0.551",
    "CCHP": "10", "P2G": "3", "EB1": "0", "EB2": "0", "GB1": "0", "GB2": "0", "GB3": "0", "EC1": "0", "EC2": "0",
    "ES1": "1", "ES2": "0.5", "ES3": "0", "ES4": "0", "ES5": "0", "ES6": "0", "ES7": "-3", "TS1": "0", "TS2": "0",
}


def _dec(s: str) -> int:
    return len(s.split(".")[1]) if "." in s else 0


def table_e1_rows(ws) -> list:
    L = ws.labels
    WT, PV, ES = ws.mat("WT"), ws.mat("PV"), ws.mat("ES")
    EB, GB, TS, EC = ws.mat("EB"), ws.mat("GB"), ws.mat("TS"), ws.mat("EC")
    P2G = ws.mat("P2G")
    rows = []

    def add(dev, network, idx_local, quantity, value, src):
        node = {"E": L["ebus"], "H": L["hnode"], "G": L["gnode"], "C": L["cnode"]}[network][int(idx_local) - 1]
        printed = PAPER_TABLE_E1[dev]
        d = _dec(printed)
        run_fmt = f"{value:.{d}f}"
        if run_fmt in ("-0", "-0.0"):
            run_fmt = run_fmt[1:]
        rows.append(dict(device=dev, network=network, local_idx=int(idx_local), global_node=node, quantity=quantity,
                         value_run=float(value), value_run_at_paper_precision=run_fmt, paper_printed=printed,
                         match=float(run_fmt) == float(printed), source=src))

    for i in range(WT.shape[0]):
        add(f"WT{i+1}", "E", WT[i, 0], "electric output MW", WT[i, 1], "WT(:,2)=Time_WT(abc,:) MAIN L435")
    for i in range(PV.shape[0]):
        add(f"PV{i+1}", "E", PV[i, 0], "electric output MW", PV[i, 1], "PV(:,2)=Time_PV(abc,:) MAIN L436")
    add("CCHP", "H", 104, "heat output MW (heat-led set point)", ws.scalar("CCHP_H"), "CCHP_H (Hdata nodeH(104,4))")
    add("P2G", "E", P2G[0, 0], "electric consumption MW", P2G[0, 2], "P2G(3) (WT_PV_ES_P2G.m)")
    for i in range(EB.shape[0]):
        add(f"EB{i+1}", "H", EB[i, 0], "heat output MW (EB_E elec input = %g)" % EB[i, 3], EB[i, 2], "EB(:,3)")
    for i in range(GB.shape[0]):
        add(f"GB{i+1}", "H", GB[i, 0], "heat output MW (GB_G gas input = %g m3/h)" % GB[i, 3], GB[i, 2],
            "GB(:,3); MAIN assembles the GB rows at permuted nodes (DI-12), latent at 0")
    for i in range(EC.shape[0]):
        add(f"EC{i+1}", "C", EC[i, 0], "cold output MW (EC_E elec input = %g)" % EC[i, 3], EC[i, 2], "EC(:,3)")
    for i in range(ES.shape[0]):
        add(f"ES{i+1}", "E", ES[i, 0], "discharge(+)/charge(-) MW", ES[i, 1], "ES(:,2)")
    for i in range(TS.shape[0]):
        add(f"TS{i+1}", "H", TS[i, 0], "discharge(+)/charge(-) MW", TS[i, 1], "TS(:,2)")
    return rows


def table_e1_supplement(ws) -> list:
    """Run outputs that Table E1 does not print but the paper text quotes (§5.1)."""
    rb = ws.mat("Results_E_bus")
    s = [
        ("DS (slack, N1) P", ws.scalar("DS_P_E"), "MW", "E_results.gen(1,2)", "paper 8.9276 (not reproducible, DI-06)"),
        ("DS (slack, N1) Q", ws.scalar("DS_Q_E"), "Mvar", "E_results.gen(1,3)", "paper 19.6364 (initial-Q case, DI-04)"),
        ("CCHP electric P (N64)", ws.scalar("CCHP_E"), "MW", "CCHP_E; = E_results.gen(2,2), named WT1_P_E in MAIN L565 (DI-07)", "paper 14.178"),
        ("CCHP Q (N64)", float(rb[110, 4]), "Mvar", "Results_E_bus(111,5); named WT1_Q_E in MAIN L566 (DI-07)", "paper -5.701"),
        ("WT1+ES7 bus Q (N19)", float(rb[18, 4]), "Mvar", "Results_E_bus(19,5); named CCHP_Q_E in MAIN L568 (DI-07/08)", "paper 5.82"),
        ("CCHP gas (N64)", ws.scalar("CCHP_G"), "m3/h", "CCHP_G", "paper 3555.2"),
        ("CCHP cold (N64)", ws.scalar("CCHP_C"), "MW", "CCHP_C", "paper 7.934 (initial cold allocation, DI-05)"),
        ("P2G gas (N134)", ws.scalar("P2G_G"), "m3/h", "P2G_G", "paper 168.5"),
        ("GS1 (N62)", ws.scalar("GS1_G"), "m3/h", "GS1_G", "paper 3925"),
        ("HS1 (N62)", ws.scalar("HS1_H"), "MW", "HS1_H (omits H104 supply loss, DI-11)", "paper 19.506"),
        ("HS2 (N58)", ws.scalar("HS2_H"), "MW", "HS2_H", "set point 10.001"),
        ("electric P load total", float(rb[:, 5].sum()), "MW", "sum Results_E_bus(:,6) incl. 3 MW P2G", "paper 48.857 + P2G 3"),
        ("electric Q load total", float(rb[:, 6].sum()), "Mvar", "sum Results_E_bus(:,7) = timeloadQ(1,:)", "paper 18.271 (Edata initial Q, DI-04)"),
        ("electric P loss", float(ws.mat("Results_E_branch")[:, 7].sum()), "MW", "sum abs(Pf+Pt)", "paper 1.145"),
        ("electric Q loss", float(ws.mat("Results_E_branch")[:, 8].sum()), "Mvar", "sum abs(Qf+Qt)", "paper 1.48"),
        ("heat 'loss' as reported", float(ws.col("Q_loss_H").sum()), "MW", "sum Q_loss_H (FAULTY, DI-09)", "paper 1.242; physical 0.94594"),
        ("cold 'loss' as reported", float(ws.col("Q_loss_C").sum()), "MW", "sum Q_loss_C (cold gain, sign lost, DI-10)", "-"),
    ]
    return [dict(quantity=a, value_run=b, unit=c, source=d, paper_or_note=e) for a, b, c, d, e in s]


def write_table_e1(ws, out_dir: Path) -> dict:
    rows = table_e1_rows(ws)
    keys = ["device", "network", "local_idx", "global_node", "quantity", "value_run", "value_run_at_paper_precision",
            "paper_printed", "match", "source"]
    write_csv(out_dir / "table_E1.csv", keys, [[r[k] for k in keys] for r in rows],
              [f"Table E1 redrawn from workspace sha256={ws.sha256}; paper values transcribed from "
               "2026_IES134_system.pdf p.32 [P]"])
    sup = table_e1_supplement(ws)
    k2 = ["quantity", "value_run", "unit", "source", "paper_or_note"]
    write_csv(out_dir / "table_E1_supplement.csv", k2, [[r[k] for k in k2] for r in sup])
    # markdown in the paper's two-column layout
    left = [r for r in rows if r["device"].startswith(("WT", "PV"))]
    right = [r for r in rows if not r["device"].startswith(("WT", "PV"))]
    lines = ["# Table E1 — 多能流计算各设备运行情况 / Output status of each equipment (redraw)", "",
             f"Source: R1 legacy workspace (sha256 `{ws.sha256[:16]}…`), abc=1. Values shown at the paper's printed "
             "precision; ✓ = equal to the printed value. Full precision in `table_E1.csv`.", "",
             "| 设备 | 功率(MW) | paper | | 设备 | 功率(MW) | paper | |", "|---|---|---|---|---|---|---|---|"]
    for i in range(max(len(left), len(right))):
        a = left[i] if i < len(left) else None
        b = right[i] if i < len(right) else None
        ca = f"| {a['device']} | {a['value_run_at_paper_precision']} | {a['paper_printed']} | {'✓' if a['match'] else '✗'} " if a else "| | | | "
        vb = b["value_run_at_paper_precision"] + ("(热)" if b and b["device"] == "CCHP" else "") if b else ""
        cb = f"| {b['device']} | {vb} | {b['paper_printed']}{'(热)' if b['device']=='CCHP' else ''} | {'✓' if b['match'] else '✗'} |" if b else "| | | | |"
        lines.append(ca + cb)
    lines += ["", "注：P2G 表示其消耗的电功率，电储能、热储能放能为正，充能为负 (as in the paper).", "",
              f"Matches: {sum(r['match'] for r in rows)}/{len(rows)}.", "",
              "## Supplement — run outputs quoted in the paper text (§5.1)", "",
              "| quantity | run value | unit | source | paper / note |", "|---|---|---|---|---|"]
    for r in sup:
        lines.append(f"| {r['quantity']} | {r['value_run']:.6g} | {r['unit']} | {r['source']} | {r['paper_or_note']} |")
    write_text(out_dir / "table_E1.md", "\n".join(lines) + "\n")
    return {"table_E1.csv": out_dir / "table_E1.csv", "table_E1.md": out_dir / "table_E1.md",
            "table_E1_supplement.csv": out_dir / "table_E1_supplement.csv", "n_match": sum(r["match"] for r in rows),
            "n_rows": len(rows)}


# ----------------------------------------------------------------------------- manifest
def env_info(fs=None) -> dict:
    import matplotlib
    import scipy
    info = {"python": platform.python_version(), "platform": platform.platform(), "numpy": np.__version__,
            "scipy": scipy.__version__, "matplotlib": matplotlib.__version__}
    if fs is not None:
        info["fonts"] = {"latin": fs.latin, "cjk": fs.cjk}
    return info


def file_entry(p: Path, root: Path) -> dict:
    return {"path": str(p.relative_to(root)) if str(p).startswith(str(root)) else str(p),
            "sha256": sha256_file(p), "bytes": p.stat().st_size}


def write_manifest(path: Path, payload: dict):
    write_text(path, json.dumps(payload, indent=1, ensure_ascii=False, default=str) + "\n")
