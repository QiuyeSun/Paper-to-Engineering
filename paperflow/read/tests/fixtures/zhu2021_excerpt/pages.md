<!-- excerpt of a MinerU rendering (paperflow-mineru-pages/2); see NOTICE.txt -->

<!-- page 7 -->

## 3.3 Calculation steps

In this paper, the integrated solution method is used to solve the multi-energy flow of the electric-gas-thermal IES. This method has the advantages of fewer solving steps and faster calculation speed. The iterative calculation is carried out based on the Newton-Raphson method, and the specific steps are as follows:

## 4 Results and discussions

The studies carried out in this paper use the R2019b version of MATLAB software, and a desktop computer operating with 64-bit Windows 10, Intel Core i7-6500U CPU, 2.5 GHz frequency and 4 GB memory. Based on the above model and the integrated multi-energy flow calculation method, the park level electricity-gas-thermal IES shown in Fig. 8 is simulated. The park IES system consists of an 8-node natural gas system, a 14-node district heating system and an IEEE 39 nodes electric power system. The natural gas network contains a gas turbinedriven compressor operating at constant compression ratio, and there is no loop in the network. The electric system is connected to the bulk power grid, while the CHP system couples the three electricity-gas-heat networks, working in the FTL mode. The balance node of the electric system is the node connected to the bulk power grid, while for the natural gas system it is the node connected to the gas source, and for the thermal system it is node 14 connected to the CHP system. The detailed parameters of each energy network are shown in Section 6.3.


<!-- page 8 -->

## 4.3 Coupling analysis

In Section 6.3, the power flow results of the electricity system before and after the heat load change are provided. The data shows that before and after the increase of thermal load, the voltages of the load nodes in the electricity system fluctuate from 0.9848–1.0450 p.u. to 0.9848–1.0454 p.u.. The active power output of node 30 in the electricity system connected to the CHP system increases from 2.3853 p.u. to 3.7075p .u., while the active power output of node 39 (the bulk power grid) decreases from 1.5520 p.u. to 1.3313 p.u.. As shown in Figs. 9 and 10, the


<!-- page 10 -->

<!-- table label="Table 4" page=10 cols=2 merged=0 -->
Table 4 Gas load data of the natural gas system
| Node number | Gas load/m3/h |
| 2 | 0 |
| 3 | 1100.0 |
| 4 | 1800.0 |
| 5 | 0 |
| 6 | 0 |
| 7 | 2008.0 |
| 8 | Related to the CHP system |

<!-- table label="Table 5" page=10 cols=5 merged=0 -->
Table 5 Pipeline data of the natural gas system
| Pipe number | Src-node | Dst-node | Length/m | Diameter/mm |
| 1 | 1 | 2 | 390 | 150 |
| 2 | 2 | 5 | 1600 | 150 |
| 3 | 2 | 3 | 500 | 150 |
| 4 | 2 | 4 | 400 | 150 |
| 5 | 6 | 7 | 600 | 150 |
| 6 | 7 | 8 | 400 | 150 |


<!-- page 11 -->

<!-- table label="Table 6" page=11 cols=3 merged=0 -->
Table 6 Heat load data of the thermal system Table 8 Power flow results of the electricity system
| Node number | Heat power/W | Output temperature/°C |
| 1 | 50,000 | 40 |
| 2 | 50,000 | 40 |
| 3 | 50,000 | 40 |
| 4 | 50,000 | 40 |
| 5 | 100,000 | 40 |
| 6 | 50,000 | 40 |
| 7 | 10,000 | 40 |
| 8 | 50,000 | 40 |
| 9 | 80,000 | 40 |
| 10 | 100,000 | 40 |
| 11 | 50,000 | 40 |
| 12 | 50,000 | 40 |
| 13 | 100,000 | 40 |
