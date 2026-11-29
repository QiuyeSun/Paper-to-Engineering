# Standard test systems (`stdcases/`)

Public benchmark data, pre-installed so you do not need a network connection. Use these files when the paper
says its case is a standard system ("IEEE 33-bus", "IEEE 37-node feeder", "Belgian 20-node gas network",
"GasLib-40", "Barry Island", ...). **Only input data is here** – no published power-flow or gas-flow solutions.

If the paper MODIFIES a standard system (extra DG, changed loads, a coupled gas/heat network of its own, time
series), the standard file covers only the unmodified part: take the modifications from the paper, and list every
value you had to assume in ASSUMPTIONS.md. Always say in ASSUMPTIONS.md which file of this library you used.

`INDEX.json` lists every system with its source URL, licence and SHA-256 of each file; `SHA256SUMS` covers the
whole folder. `stdcases.py` has loaders (pure Python + numpy/pandas):

```python
import sys; sys.path.insert(0, "stdcases")
import stdcases as sc
sc.list_cases("gas")
mpc = sc.load_matpower("case33bw")      # numpy arrays in MATPOWER column order (bus ids 1-based)
net = sc.to_pandapower("case69")        # pandapower net (check counts after converting)
f   = sc.load_feeder("ieee37")          # f["lines"], f["spot_loads"], f["configs"][721]["Z_ohm_per_mile"], f["tables"]
g   = sc.load_belgian()                 # g["nodes"], g["supplies"], g["pipes"]
G   = sc.load_gaslib("GasLib-40")       # G["nodes"], G["arcs"], G["nominations"]
b   = sc.load_barry()                   # Barry Island network, loads, CHP data
```

## Contents

| Folder | Systems | Notes |
|---|---|---|
| `electric/matpower/` | MATPOWER 8.1 cases. Transmission: case4gs, case5, case6ww, case9, case14, case24_ieee_rts, case30, case_ieee30, case39, case57, case89pegase, case118, case145, case300, case1354pegase, case2383wp, case_RTS_GMLC. Distribution (radial): case4_dist, case10ba, case12da, case15da, case15nbr, case16am, case16ci, case17me, case18, case18nbr, case22, case28da, **case33bw** (IEEE 33-bus, Baran & Wu), case33mg, case34sa, case38si, case51ga, case51he, **case69** (IEEE 69-bus), case70da, case74ds, case85, case94pi, case118zh, case136ma, case141 | BSD-3 (LICENSE.MATPOWER). Each file's header cites its original source. pandapower also ships many of them (`pandapower.networks.case33bw()` etc.); the `.m` files are the reference. |
| `electric/ieee_feeders/ieee13`, `ieee34`, `ieee37`, `ieee123` | IEEE PES radial test feeders (unbalanced, three-phase) | CSV = raw dumps of the original .xls sheets: line segments (node A, node B, length in **ft**, configuration), overhead/underground configurations, spot and distributed loads (kW/kVAr per phase, model codes Y/D-PQ, -I, -Z), capacitors, regulators, transformers, switches. `impedance_matrices.txt` = the phase impedance (ohm/**mile**) and susceptance (µS/mile) matrices of every configuration from the IEEE document. The IEEE 37 feeder is underground, delta-connected, 4.8 kV, unbalanced spot loads; its regulator is two open-delta single-phase units (AB, CB). `*.tcw` = original WindMil model files (binary). |
| `electric/ieee_feeders/common/` | conductor and cable data shared by the feeders | for building impedances with Carson's equations if needed |
| `gas/belgian20/` | Belgian 20-node gas network (De Wolf & Smeers 2000) | nodes (demand, pressure bounds), six supplies, 24 pipes incl. parallel duplicates, Weymouth-type constant C2: flow = sqrt(C2·(p_i² − p_j²)), flow in 10⁶ m³/day, p in bar. See its README. |
| `gas/gaslib/GasLib-11`, `-24`, `-40`, `-134`, `-135`, `-582`, `-4197` | GasLib instances (XML): `.net` topology and pipe data, `.scn` nominations, `.cs` compressor stations | CC BY 3.0. GasLib-134 has one `.scn` per day (Nominations-134-…). GasLib-582 (8454 nominations) and -4197 (2859) keep their nominations in `nominations.zip`: `sc.gaslib_scenarios('GasLib-582')`, `sc.load_gaslib('GasLib-582', scenario=name)`. GasLib-134 is the Greek transmission network. |
| `gas/gaslib/gasmodels_matgas/` | GasLib-40, -135, -582 in the GasModels.jl "matgas" format (already parsed, per-unit conventions in the file header) | LANL BSD-style licence |
| `heat/barry_island/` | Barry Island district heating network (32 nodes, 32 pipes, one loop) + 9-bus 11 kV grid + 3 CHP units (Liu et al. 2016) | CC BY 4.0. Pipe length/diameter/heat-loss coefficient/roughness, loads (MW), supply/return temperatures, grid line and transformer data. Ambient temperature (10 °C) is inferred, not printed. |

Not here (not public as a standard file): author-modified cases, coupled IEEE-bus + gas-node systems built by
individual groups (e.g. "IEEE 39-bus + 20-node gas" combinations), time series of specific papers. Those need the
paper's own data; if it is missing, the result stays a known gap.

Units and conventions differ between sources (ft vs mile, MW vs kW, bar vs MPa, 10⁶ m³/day vs kg/s). Convert
explicitly and state the conversion in ASSUMPTIONS.md.
