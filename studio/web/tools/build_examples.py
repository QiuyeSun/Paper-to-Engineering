#!/usr/bin/env python3
"""Example data behind the four quick questions -> studio/web/static/v2/data/examples/<id>/*.csv

    python3 studio/web/tools/build_examples.py --stdcases BATCH_ROOT/kit/stdcases

Networks are public test systems (source in column ``source``: "standard test system"); droop settings, coupling devices,
the medium-pressure gas network and the load steps are the question's own data ("given by the user").
"""
import argparse
import csv
import json
import re
from pathlib import Path

STD, USER = "standard test system", "given by the user"
OUT = Path(__file__).resolve().parents[1] / "static/v2/data/examples"


def write(rel, head, rows, source):
    p = OUT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow([*head, "source"])
        w.writerows([*r, source] for r in rows)


def matpower(path, block):
    body = re.search(r"mpc\." + block + r" = \[[^\n]*\n(.*?)\n\];", path.read_text(), re.S).group(1)
    return [[float(x) for x in line.split(";")[0].split()] for line in body.splitlines() if line.strip() and not line.strip().startswith("%")]


def electric(std, name, ex):
    f = std / f"electric/matpower/{name}.m"
    write(f"{ex}/bus.csv", ["bus", "P_load_kW", "Q_load_kvar", "base_kV"], [[int(r[0]), r[2], r[3], r[9]] for r in matpower(f, "bus")], STD)
    write(f"{ex}/line.csv", ["from", "to", "R_ohm", "X_ohm"], [[int(r[0]), int(r[1]), r[2], r[3]] for r in matpower(f, "branch") if r[10]], STD)


def heat(std, ex):
    h = json.loads((std / "heat/barry_island/barry_island_inputs.json").read_text())["network"]["heat"]
    write(f"{ex}/heat_node.csv", ["node", "role", "heat_load_kW"], [[n["id"], n["role"], round(1000 * n.get("load_MW", 0), 3)] for n in h["nodes"]], STD)
    write(f"{ex}/heat_pipe.csv", ["pipe", "from", "to", "length_m", "diameter_mm", "heat_loss_W_per_mK", "roughness_mm"],
          [[p["id"], p["from"], p["to"], p["L_m"], p["D_mm"], p["lambda_W_mK"], p["rough_mm"]] for p in h["pipes"]], STD)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stdcases", required=True, type=Path)
    std = ap.parse_args().stdcases
    # 1 islanded microgrid: 38-bus feeder (Singh and Misra 2007), five droop-controlled inverters at buses 34-38
    electric(std, "case38si", "microgrid")
    write("microgrid/dg_droop.csv", ["bus", "S_rated_kVA", "f0_Hz", "kp_Hz_per_kW", "V0_pu", "kq_pu_per_kvar"],
          [[b, s, 50.25, round(0.5 / (0.9 * s), 8), 1.03, round(0.05 / (0.6 * s), 8)] for b, s in ((34, 1500), (35, 1000), (36, 1000), (37, 800), (38, 700))], USER)
    write("microgrid/limits.csv", ["quantity", "min", "max", "unit"], [["frequency", 49.5, 50.5, "Hz"], ["bus_voltage", 0.94, 1.06, "pu"]], USER)
    # 2 electricity-gas-heat: 33-bus feeder (Baran and Wu 1989), 32-node heat network (Liu et al. 2016), 11-node medium-pressure gas network
    electric(std, "case33bw", "ies")
    heat(std, "ies")
    write("ies/gas_node.csv", ["node", "load_Nm3_per_h", "role"], [[1, 0, "gate station, fixed 0.40 MPa gauge"], [2, 60, "load"], [3, 90, "load"], [4, 120, "load"], [5, 80, "load"],
          [6, 110, "load"], [7, 70, "load"], [8, 100, "load"], [9, 0, "CHP unit"], [10, 0, "gas boiler"], [11, 85, "load"]], USER)
    write("ies/gas_pipe.csv", ["pipe", "from", "to", "length_m", "diameter_mm", "roughness_mm"], [[1, 1, 2, 420, 150, .05], [2, 2, 3, 380, 125, .05], [3, 3, 4, 450, 100, .05], [4, 4, 5, 400, 80, .05],
          [5, 5, 6, 360, 80, .05], [6, 6, 2, 500, 100, .05], [7, 3, 7, 320, 80, .05], [8, 4, 8, 300, 80, .05], [9, 2, 9, 350, 100, .05], [10, 6, 10, 280, 80, .05], [11, 5, 11, 340, 65, .05]], USER)
    write("ies/coupling.csv", ["device", "heat_node", "bus", "gas_node", "mode", "heat_output_kW", "electric_efficiency", "heat_efficiency"], [["CHP unit", 1, 18, 9, "heat balance of the network", "", .35, .45],
          ["gas boiler", 31, "", 10, "fixed heat output", 700, "", .92], ["electric boiler", 32, 25, "", "fixed heat output", 300, "", .98]], USER)
    write("ies/limits.csv", ["quantity", "min", "max", "unit"], [["bus_voltage", .90, 1.05, "pu"], ["gas_pressure_gauge", .20, .40, "MPa"], ["gas_velocity", "", 20, "m/s"],
          ["supply_temperature_at_load", 60, "", "degC"], ["water_velocity", "", 2, "m/s"]], USER)
    # 3 gas transient: Belgian 20-node network (De Wolf and Smeers 2000), power-plant demand step at node 16
    g = std / "gas/belgian20"
    pipes = list(csv.DictReader((g / "pipes.csv").open()))
    write("gas/pipe.csv", ["pipe", "from", "to", "diameter_m", "length_km", "C2_(1e6m3/day)^2_per_bar2"], [[p["pipe"], p["from"], p["to"], p["diameter_m"], p["length_km"], p["C2"]] for p in pipes], STD)
    write("gas/node.csv", ["node", "demand_1e6m3_per_day", "p_min_bar", "p_max_bar"], [[n["node"], n["demand_1e6m3_per_day"], n["p_min_bar"], n["p_max_bar"]] for n in csv.DictReader((g / "nodes.csv").open())], STD)
    write("gas/supply.csv", ["node", "mode", "value", "unit"], [[1, "fixed flow", 7.58, "1e6m3/day"], [2, "fixed flow", 5.83, "1e6m3/day"], [5, "fixed flow", 1.95, "1e6m3/day"], [13, "fixed flow", .83, "1e6m3/day"],
          [14, "fixed flow", .67, "1e6m3/day"], [8, "fixed pressure", 63, "bar"]], USER)
    write("gas/demand_profile_node16.csv", ["time_h", "demand_factor"], [[0, 1], [2, 1], [3, 1.3], [9, 1.3], [10, 1], [24, 1]], USER)
    # 4 heat: 32-node looped network, output shifted from the source at node 1 to the sources at nodes 31 and 32
    heat(std, "heat")
    write("heat/source_cases.csv", ["case", "node1_kW", "node31_kW", "node32_kW", "supply_temperature_degC", "return_temperature_at_load_degC", "ambient_temperature_degC"],
          [["A", "balance", 700, 300, 70, 30, 10], ["B", "balance", 1300, 650, 70, 30, 10]], USER)
    for f in sorted(OUT.rglob("*.csv")):
        print(f.relative_to(OUT), sum(1 for _ in f.open()) - 1)


if __name__ == "__main__":
    main()
