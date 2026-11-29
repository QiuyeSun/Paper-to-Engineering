<!-- excerpt of a MinerU rendering (paperflow-mineru-pages/2); see NOTICE.txt -->

<!-- page 9 -->



<!-- table label="" page=9 cols=4 merged=0 -->
Heat and electrical power from three sources.
|  | Source 1 (electricity slack busbar) | Source 2 (heat slack node) | Source 3 (non-slack) |
| Heat power | Unknown | Unknown | Unknown |
| Electrical power | Unknown | Unknown | Unknown |
| Heat-to-power ratio or Z ratio | Known | Known | Known |

## 6.1. Network description

## 6.1.1. Electricity network

The schematic diagram of the electric power distribution network is shown in Fig. 11. The electrical power is supplied to 5 lumped electrical loads through an 11/0.433 kV transformer at each feeder. Source 1 is connected to the 11 kV distribution network through a 33/11.5 kV transformer. Busbar ix is the slack busbar.

For the electricity network, the following assumptions were made:

(1) The base apparent power is 1 MVA and base voltage is 11 kV.

(2) The impedance of 185 mm<sup>2</sup> cable is 0.164+j0.080 X/km [47].

(3) 33/11.5 kV 15 MVA transformer has an impedance of 18% and X/R ratio of 15 [47].

(4) Active power of 5 lumped electrical loads at each load busbar:

$$
\begin{array}{l} P _ {i} = 0. 2 \mathrm{MW} _ {e}, \\ P _ {i i i} = 0. 5 \mathrm{MW} _ {e}, \\ P _ {i v} = 0. 5 \mathrm{MW} _ {e}, \\ P _ {v} = 0. 2 \mathrm{MW} _ {e}, \\ P _ {v i} = 0. 2 \mathrm{MW} _ {e}. \end{array}
$$

5) Power factor of each electrical load: $p . f . = 1$

6) Voltage magnitude of each Source:

$$
\begin{array}{l} | V _ {1, \text {source}} | = 1. 0 2 \text {p.u.}, \\ | V _ {2, \text {source}} | = 1. 0 5 \text {p.u.}, \\ | V _ {3, \text {source}} | = 1. 0 5 \text {p.u.} \end{array}
$$

7) Voltage angle of Source 1: $\theta _ { 1 , s o u r c e } = 0 ^ { \circ }$


## 6.1.2. Heat network

The schematic diagram of the heat network is shown in Fig. 10. The network parameters are presented in Appendix A. It was assumed that the heat power of the loads is known. The heat power of the loads $( \mathrm { M W } _ { t h } )$ are shown in Fig. 10. The total heat power of all loads is 2:164 $\mathrm { M W } _ { t h }$ . Node 1, node 11 and node 31 correspond to three sources. Node 1 is the heat slack node.

It was assumed that:

(1) Supply temperature at each source: $T _ { s , s o u r c e } = 7 0 ^ { \circ } { \mathrm { C } } .$

(2) Outlet temperature (return temperature before mixing) at each heat load: $T _ { o , l o a d } = 3 0 ^ { \circ } \mathrm { C } .$

## 6.1.3. CHP units

For the gas turbine CHP unit at Source 1, the relation between the heat and electrical power generation was calculated using the equation:

$$
c _ {m 1} \bigg | = \frac {\emptyset_ {C H P 1}}{P _ {C H P 1}}\tag{29}
$$

where $c _ { m 1 }$ is the heat-to-power ratio, $c _ { m 1 } = 1 . 3$ [48,49]. $\Phi _ { C H P 1 } \mathrm { ~ ( M W } _ { t h } )$ is the useful heat output. $P _ { C H P 1 } \ ( \mathrm { M W } _ { e } )$ is the electrical power output. Both variables are unknown in this case study.

For the extraction steam turbine CHP unit at Source 2, the Z ratio was used to calculate the heat output [45]:

$$
Z _ {2} \left| = \frac {\Delta \emptyset_ {2}}{\Delta P _ {2}} = \frac {\emptyset_ {C H P 2} - \emptyset_ {c o n 2}}{P _ {c o n 2} - P _ {C H P 2}} \right.\tag{30}
$$

where $Z _ { 2 }$ is the Z ratio, $Z _ { 2 } = 8 . 1 \ [ 4 5 ] . \ \Delta \emptyset _ { 2 }$ is the increased heat recovery and DP is reduced electrical power output. $\Phi _ { C H P 2 } \ \left( \mathrm { M W } _ { t h } \right)$ is the useful heat output. $P _ { C H P 2 } ( \mathsf { M W } _ { e } )$ is the electrical power output. Both variables are unknown in this case study. $P _ { c o n 2 }$ is the electrical power generation of the extraction unit in full condensing mode. In this mode, the heat generation is zero, thus $\varnothing _ { c o n 2 } = 0$ . In this case study, $P _ { c o n 2 } = 0 . 6 \ : \mathrm { M W } _ { t h }$

<!-- printed page label: 1246 -->
X. Liu et al./Applied Energy 162 (2016) 1238–1250



<!-- page 10 -->

where $f _ { i , s o u r c e }$ is the fuel cost of Source $i ( \mathbf { f } / h ) . ~ a _ { i } , ~ b _ { i }$ and $c _ { i }$ are constants. i ¼ 1; 2; 3. It is assumed $a _ { 1 } = 0 . 2 , \ b _ { 1 } = 1 3 , \ c _ { 1 } =$ 50; $a _ { 2 } = 0 . 1 , \ b _ { 2 } = 1 2 . 5 , \ c _ { 2 } = 5 0 , \ a _ { 3 } = 0 . 4 , \ b _ { 3 } = 1 2 , \ c _ { 3 } = 5 0 \ [ 2 7 ]$


<!-- page 11 -->

## 6.2. Results

The Barry Island case study examined how electrical and heat demands in a self-sufficient system (no interconnection with external systems) were met using CHP units. The results of the decomposed and integrated methods were very close at $1 0 ^ { - 3 }$ precision and the results of the integrated method were presented. The variables of the electrical and heat networks with reference to peak heat load conditions were calculated as shown in Fig. 12.



For the power flow, the result of the heat and electrical power supplied from CHP units at Source 1, Source 2 and Source 3 was shown in Fig. 12 (a), where the generation of Source 3 was given.

For the simple optimal dispatch, the results were shown in Fig. 12(b). The incremental fuel cost k was calculated as 12.60 £/ MW h. The total cost ofSource 1, Source 2 and Source 3 for supplying electricity over an hour was: $5 4 . 7 5 + 5 6 . 2 5 + 5 9 . 2 2 = 1 7 0 . 2 2 \ : \mathrm { { E / h } . }$ Substituting the power flow results as shown in Fig. 12(a) into the fuel cost function of the sources, the total fuel cost was calculated as 170.60 £/h. Comparing the two results, the solution of optimal dispatch saved 0.38 £/h.


<!-- page 12 -->

<!-- table label="Table 4" page=12 cols=7 merged=0 -->
Table 4 Pipe parameters for the Barry Island case study.
| Pipe no. | From node | To node | Length (m) | Diameter (mm) | Heat transfer coefficient (W/ mK) | Roughness (mm) |
| 01 | 01 | 02 | 257.6 | 125 | 0.321 | 0.4 |
| 02 | 02 | 03 | 97.5 | 40 | 0.21 | 0.4 |
| 03 | 02 | 04 | 51 | 40 | 0.21 | 0.4 |
| 04 | 02 | 05 | 59.5 | 100 | 0.327 | 0.4 |
| 05 | 05 | 06 | 271.3 | 32 | 0.189 | 0.4 |
| 06 | 05 | 07 | 235.4 | 65 | 0.236 | 0.4 |
| 07 | 07 | 08 | 177.3 | 40 | 0.21 | 0.4 |
| 08 | 07 | 09 | 102.8 | 40 | 0.21 | 0.4 |
| 09 | 07 | 10 | 247.7 | 40 | 0.21 | 0.4 |
| 10 | 05 | 11 | 160.8 | 100 | 0.327 | 0.4 |
| 11 | 11 | 12 | 129.1 | 40 | 0.21 | 0.4 |
| 12 | 11 | 13 | 186.1 | 100 | 0.327 | 0.4 |
| 13 | 13 | 14 | 136.2 | 80 | 0.278 | 0.4 |
| 14 | 14 | 15 | 41.8 | 50 | 0.219 | 0.4 |
| 15 | 15 | 16 | 116.8 | 32 | 0.189 | 0.4 |
| 16 | 15 | 17 | 136.4 | 32 | 0.189 | 0.4 |
| 17 | 14 | 18 | 136.4 | 32 | 0.189 | 0.4 |
| 18 | 14 | 19 | 44.9 | 80 | 0.278 | 0.4 |
| 19 | 19 | 20 | 136.4 | 32 | 0.189 | 0.4 |
| 20 | 19 | 21 | 134.1 | 32 | 0.189 | 0.4 |
| 21 | 19 | 22 | 41.7 | 65 | 0.236 | 0.4 |
| 22 | 22 | 23 | 161.1 | 32 | 0.189 | 0.4 |
| 23 | 22 | 24 | 134.2 | 32 | 0.189 | 0.4 |
| 24 | 22 | 25 | 52.1 | 65 | 0.236 | 0.4 |
| 25 | 25 | 26 | 136 | 32 | 0.189 | 0.4 |
| 26 | 25 | 27 | 123.3 | 32 | 0.189 | 0.4 |
| 27 | 25 | 28 | 61.8 | 40 | 0.21 | 0.4 |
| 28 | 28 | 29 | 95.2 | 32 | 0.189 | 0.4 |
| 29 | 28 | 30 | 105.1 | 32 | 0.189 | 0.4 |
| 30 | 31 | 28 | 70.6 | 125 | 0.321 | 0.4 |
| 31 | 31 | 7 | 261.8 | 125 | 0.321 | 0.4 |
| 32 | 32 | 11 | 201.3 | 125 | 0.321 | 0.4 |
