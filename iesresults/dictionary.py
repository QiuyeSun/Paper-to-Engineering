"""The quantity catalog of IES-Results v1: unit and Chinese / English description of every quantity an adapter writes.

Keys are (element_type, carrier, quantity); a few quantities have a table-specific entry (table, element_type, carrier,
quantity) that wins over the generic one (e.g. 'Pd' in inputs = the load as given in the case, 'Pd' in results_nodes =
the load as solved at a device port bus).  Units are the legacy native units of ``iescore.results.long_rows`` (MW,
Mvar, p.u., deg, m3/h, kPa, t/h, kg/s, degC, Pa) and are never converted.  A package's dictionary.csv holds one row per
(table, element_type, carrier, quantity) that occurs in it; the writer refuses a quantity that has no entry here (or in
the extra entries an adapter passes), so every column a plotting script reads is documented.

Sign conventions (heat and cold networks):
  * node 'phi' (input): net demand, load > 0, fixed source < 0, slack 0.
  * node 'power': a magnitude by role, positive for loads (role 1, consumption) AND for sources and the slack (roles
    2 / 3, supplied power); use 'role' or 'phi' for the direction.  'q': withdrawal > 0, injection < 0.
  * 'loss_ambient_*', 'heat_loss_supply/return': the heat flow from the water to the ambient (positive when the water
    is warmer than the ambient).  In a heat network that is heat lost.  In a cold network (water colder than the
    rooms) a positive value is cooling GAINED when the ambient is colder than the water (IES134: Ta = -5 degC), a
    negative value is cooling lost; 'cooling_loss_total' = -(loss_ambient_supply + loss_ambient_return) is the
    explicitly signed cooling loss.  System 'balance': heat = source - load - (supply + return loss); cold = source -
    load + (supply + return loss) (iescore.results.summary: net.s = -1 for a cold network).
"""
from __future__ import annotations

E, G, H, C = ("electric",), ("gas",), ("heat",), ("cold",)
HC = ("heat", "cold")
ALL4 = ("electric", "gas", "heat", "cold")

# (element_type, carriers, quantity, unit, description_zh, description_en)
_ENTRIES = [
    # ------------------------------------------------------------------ electric nodes (buses)
    ("node", E, "Vm", "p.u.", "母线电压幅值", "bus voltage magnitude"),
    ("node", E, "Va", "deg", "母线电压相角", "bus voltage angle"),
    ("node", E, "Pd", "MW", "母线有功负荷（求解时的值，含 EB/EC/P2G 等耦合设备用电）",
     "bus active load as solved (includes the electric input of coupling devices: EB, EC, P2G)"),
    ("node", E, "Qd", "Mvar", "母线无功负荷（求解时的值）", "bus reactive load as solved"),
    ("node", E, "Pg", "MW", "母线有功注入：该母线所有在运发电机有功之和", "active generation at the bus: sum over its in-service generators"),
    ("node", E, "Qg", "Mvar", "母线无功注入：该母线所有在运发电机无功之和", "reactive generation at the bus: sum over its in-service generators"),
    ("node", E, "bus_type", "-", "求解后的母线类型：1=PQ，2=PV，3=平衡节点，4=孤立（PV 转 PQ 后的最终类型）",
     "final bus type after the solve: 1 PQ, 2 PV, 3 reference (slack), 4 isolated (after PV->PQ switching)"),
    # ------------------------------------------------------------------ electric branches
    ("branch", E, "status", "-", "支路投运状态：1=投运，0=停运", "branch status: 1 in service, 0 out of service"),
    ("branch", E, "Pf", "MW", "首端注入有功", "active power injected at the from end"),
    ("branch", E, "Qf", "Mvar", "首端注入无功", "reactive power injected at the from end"),
    ("branch", E, "Pt", "MW", "末端注入有功", "active power injected at the to end"),
    ("branch", E, "Qt", "Mvar", "末端注入无功", "reactive power injected at the to end"),
    ("branch", E, "Ploss", "MW", "支路有功损耗 Pf+Pt", "branch active loss Pf + Pt"),
    ("branch", E, "Qloss", "Mvar", "支路无功损耗 Qf+Qt（含充电无功，可为负）", "branch reactive loss Qf + Qt (includes charging, may be negative)"),
    ("branch", E, "S_max", "MVA", "支路两端视在功率的较大值", "larger apparent power of the two ends"),
    # ------------------------------------------------------------------ gas nodes / pipes
    ("node", G, "P_gauge", "kPa", "节点压力（表压）", "node pressure (gauge)"),
    ("node", G, "P_law", "kPa", "管道压降方程使用的节点压力（绝对压力，或 legacy 口径下把表压当绝对压力）",
     "node pressure used in the pipe law (absolute, or gauge used as absolute in the legacy convention)"),
    ("node", G, "load", "m3/h", "节点用气负荷（标准状态，求解时的值，含 CCHP、燃气锅炉用气）",
     "node gas demand at standard state as solved (includes CCHP and gas boiler fuel)"),
    ("node", G, "supply", "m3/h", "节点气源供气（平衡气源为求解值，其余为给定值，含 P2G 产气）",
     "node gas supply (solved at the slack source, given elsewhere; includes P2G gas)"),
    ("branch", G, "f", "m3/h", "管道流量（标准状态，按数据方向带符号）", "pipe flow at standard state, signed in the data orientation"),
    ("branch", G, "Re", "-", "雷诺数（按所选模型口径）", "Reynolds number (convention of the model profile)"),
    ("branch", G, "lambda", "-", "管道摩擦系数", "pipe friction factor"),
    ("branch", G, "K", "kPa2/(m3/h)2", "管道阻力系数：P_from^2 - P_to^2 = K f|f|", "pipe resistance: P_from^2 - P_to^2 = K f |f|"),
    ("branch", G, "v", "m/s", "管道流速（legacy 工作区变量 v_G）", "pipe velocity (legacy workspace variable v_G)"),
    # ------------------------------------------------------------------ heat / cold nodes / pipes
    ("node", HC, "Ts", "degC", "供水节点温度（无流动或被剪除的节点无定义，记 nan 并给 flag）",
     "supply node temperature (undefined at pruned or stagnant nodes: nan with a flag)"),
    ("node", HC, "Tr", "degC", "回水节点温度（无流动或被剪除的节点无定义，记 nan 并给 flag）",
     "return node temperature (undefined at pruned or stagnant nodes: nan with a flag)"),
    ("node", HC, "phi", "MW", "节点净需求输入：负荷 - 固定热源 - 设备出力（负荷为正，热源为负，平衡节点为 0）",
     "node net demand input: load - fixed source - device output (load > 0, source < 0, slack 0)"),
    ("node", HC, "power", "MW", "按节点恒等式求得的节点热（冷）功率，按角色取正值：负荷节点（角色 1）为消耗功率，热源与平衡节点（角色 2/3）为供出功率，"
     "两者均为正；方向请看 role 或 phi",
     "node heat (cold) power from the nodal identities, a magnitude by role: load consumption for role 1, supplied power "
     "for roles 2 / 3 (both positive); use role or phi for the direction"),
    ("node", HC, "q", "kg/s", "节点取水流量：取水为正，注入为负（平衡节点为负的注入量）",
     "node mass withdrawal: withdrawal > 0, injection < 0 (slack: minus its injection)"),
    ("node", HC, "p", "Pa", "相对平衡节点的压力", "pressure relative to the slack node"),
    ("node", HC, "role", "-", "求解时的节点角色：0=连接点，1=负荷，2=热源，3=平衡节点", "node role as solved: 0 junction, 1 load, 2 source, 3 slack"),
    ("branch", HC, "m", "t/h", "管道质量流量（按数据方向带符号）", "pipe mass flow, signed in the data orientation"),
    ("branch", HC, "m_kgs", "kg/s", "管道质量流量（按数据方向带符号）", "pipe mass flow, signed in the data orientation"),
    ("branch", HC, "Ts_end", "degC", "到达管道下游端的供水温度", "supply water temperature arriving at the downstream end"),
    ("branch", HC, "Tr_end", "degC", "到达管道下游端（回水方向）的回水温度", "return water temperature arriving at the downstream (return) end"),
    ("branch", H, "heat_loss_supply", "MW", "供水管散热（水到环境的热流，正值为热损失）", "heat lost to ambient by the supply pipe (heat flow water -> ambient)"),
    ("branch", H, "heat_loss_return", "MW", "回水管散热（水到环境的热流，正值为热损失）", "heat lost to ambient by the return pipe (heat flow water -> ambient)"),
    ("branch", C, "heat_loss_supply", "MW", "供水管水到环境的热流：冷网中正值表示获得冷量（环境比水冷），负值表示冷量损失",
     "heat flow water -> ambient of the supply pipe: in a cold network a positive value is cooling gained (ambient colder "
     "than the water), a negative value is cooling lost"),
    ("branch", C, "heat_loss_return", "MW", "回水管水到环境的热流：冷网中正值表示获得冷量，负值表示冷量损失",
     "heat flow water -> ambient of the return pipe: in a cold network a positive value is cooling gained, a negative "
     "value is cooling lost"),
    ("branch", HC, "loss_legacy_formula", "MW", "原 Demo 损耗公式（已知缺陷：热网把供水温降算两次、漏掉回水；冷网丢失符号）",
     "loss by the legacy reporting formula (known defect: heat counts the supply drop twice and omits the return; "
     "cold loses the sign)"),
    ("branch", HC, "Re", "-", "雷诺数（仅雷诺数相关摩擦模型）", "Reynolds number (Reynolds-dependent friction laws only)"),
    ("branch", HC, "darcy_f", "-", "Darcy 摩擦系数（仅雷诺数相关摩擦模型）", "Darcy friction factor (Reynolds-dependent friction laws only)"),
    ("branch", HC, "K", "Pa/(kg/s)2", "求解状态下的管道阻力系数 p_from - p_to = K m|m|（仅雷诺数相关摩擦模型）",
     "pipe resistance at the solved state, p_from - p_to = K m |m| (Reynolds-dependent friction laws only)"),
    # ------------------------------------------------------------------ devices: generators and electric units
    ("device", E, "Pg", "MW", "发电机有功出力（平衡机为求解值，其余为给定值；耦合机组 CCHP 的出力由耦合计算得到）",
     "generator active output (solved for the slack, given otherwise; a coupling unit's (CCHP) output comes from the "
     "coupling solve)"),
    ("device", E, "Qg", "Mvar", "发电机无功出力", "generator reactive output"),
    ("device", E, "P", "MW", "单台设备的电功率（风机、光伏出力；储能放电为正、充电为负）",
     "electric power of one unit (WT, PV output; storage discharge > 0, charge < 0)"),
    # ------------------------------------------------------------------ devices: coupling units
    ("device", E, "E", "MW", "设备电功率（CCHP：发电出力；P2G：耗电，给定值；EB/EC：耗电）",
     "electric power of the device (CCHP: electric output; P2G: electric consumption, given; EB/EC: electric input)"),
    ("device", G, "G", "m3/h", "设备燃气流量（CCHP、燃气锅炉：耗气；P2G：产气）", "gas flow of the device (CCHP, gas boiler: fuel input; P2G: gas output)"),
    ("device", H, "H", "MW", "设备热功率（CCHP 热出力；EB/GB 热出力；储热放热为正）", "heat power of the device (CCHP heat output; EB/GB heat output; storage discharge > 0)"),
    ("device", C, "C", "MW", "设备冷功率（CCHP 冷出力 = 冷网平衡量；EC 冷出力）", "cold power of the device (CCHP cold output = cold slack; EC cold output)"),
    ("device", ("coupling",), "QT", "MW", "CCHP 燃料总热量 QW/eta_Q", "CCHP fuel heat QW / eta_Q"),
    ("device", ("coupling",), "QW", "MW", "CCHP 余热总量 QC + QH", "CCHP recovered waste heat QC + QH"),
    ("device", ("coupling",), "QH", "MW", "CCHP 用于供热的余热 H/eta_H", "CCHP waste heat used for heating H / eta_H"),
    ("device", ("coupling",), "QC", "MW", "CCHP 用于制冷的余热 C/COP", "CCHP waste heat used for cooling C / COP"),
    ("device", H, "H_station", "MW", "派生控制 dc_ebm/dc_ebm_cap 下电锅炉在 HS1 站供出的热功率（增量电功率 x 效率）",
     "heat an electric boiler supplies at the HS1 station under the derived controls dc_ebm / dc_ebm_cap (its added "
     "electric input x eta)"),
    ("device", H, "H_set", "MW", "设备热功率给定值（CCHP 以热定电设定值；EB/GB 热出力；储热放热为正、充热为负）",
     "heat set point of the device (CCHP heat-led set point; EB/GB heat output; storage discharge > 0, charge < 0)"),
    ("device", E, "E_set", "MW", "设备耗电给定值（EB、EC）", "electric input set point (EB, EC)"),
    ("device", G, "G_set", "m3/h", "燃气锅炉耗气给定值", "gas boiler fuel set point"),
    ("device", C, "C_set", "MW", "设备冷功率给定值（EC；不承担冷网平衡的 CCHP）", "cold set point (EC; a CCHP that is not the cold slack)"),
    # device parameters (devices.csv, record 'parameter')
    ("device", ("coupling",), "COP", "-", "吸收式制冷能效比", "absorption chiller coefficient of performance"),
    ("device", ("coupling",), "eta_H", "-", "余热供热效率", "waste-heat to heating efficiency"),
    ("device", ("coupling",), "eta_Q", "-", "余热回收率", "waste-heat recovery ratio"),
    ("device", ("coupling",), "eta_E", "-", "发电效率", "electric efficiency"),
    ("device", ("coupling",), "eta", "-", "转换效率（P2G：电转气；EB：电转热）", "conversion efficiency (P2G: power to gas; EB: power to heat)"),
    ("device", G, "LHV", "kWh/m3", "燃气低位热值", "gas lower heating value"),
    ("device", E, "cap_E", "MW", "设备电功率容量（仅派生控制使用）", "electric capacity of the device (derived controls only)"),
    ("device", E, "Pmax", "MW", "发电机有功上限", "generator active upper limit"),
    ("device", E, "Pmin", "MW", "发电机有功下限", "generator active lower limit"),
    ("device", E, "Qmax", "Mvar", "发电机无功上限", "generator reactive upper limit"),
    ("device", E, "Qmin", "Mvar", "发电机无功下限", "generator reactive lower limit"),
    ("device", E, "Vg", "p.u.", "发电机电压设定值", "generator voltage set point"),
    ("device", E, "mBase", "MVA", "发电机基准容量", "generator base MVA"),
    ("device", E, "status", "-", "发电机投运状态：1=投运，0=停运", "generator status: 1 in service, 0 out of service"),
    # ------------------------------------------------------------------ system (per carrier)
    ("system", E, "DS_P", "MW", "平衡机（配网电源）有功出力", "slack generator (distribution supply) active output"),
    ("system", E, "DS_Q", "Mvar", "平衡机（配网电源）无功出力", "slack generator (distribution supply) reactive output"),
    ("system", E, "loss_P", "MW", "电网有功损耗合计 sum(Pf+Pt)", "total active loss sum(Pf + Pt)"),
    ("system", E, "loss_Q", "Mvar", "电网无功损耗合计 sum(Qf+Qt)", "total reactive loss sum(Qf + Qt)"),
    ("system", E, "balance_P", "MW", "有功平衡残差：发电 - 负荷 - 损耗", "active balance: generation - load - loss"),
    ("system", E, "balance_Q", "Mvar", "无功平衡残差：发电 - 负荷 - 损耗", "reactive balance: generation - load - loss"),
    ("system", E, "V_min", "p.u.", "最低母线电压", "lowest bus voltage"),
    ("system", E, "V_max", "p.u.", "最高母线电压", "highest bus voltage"),
    ("system", E, "Va_min", "deg", "最小电压相角", "smallest voltage angle"),
    ("system", E, "Va_max", "deg", "最大电压相角", "largest voltage angle"),
    ("system", E, "load_P_total", "MW", "有功负荷合计（求解时的值）", "total active load as solved"),
    ("system", E, "load_Q_total", "Mvar", "无功负荷合计（求解时的值）", "total reactive load as solved"),
    ("system", E, "gen_P_total", "MW", "在运发电机有功合计", "total active output of in-service generators"),
    ("system", E, "gen_Q_total", "Mvar", "在运发电机无功合计", "total reactive output of in-service generators"),
    ("system", E, "n_V_below_min", "-", "电压低于 Vmin 的母线数（提示性）", "number of buses below Vmin (informational)"),
    ("system", E, "n_V_above_max", "-", "电压高于 Vmax 的母线数（提示性）", "number of buses above Vmax (informational)"),
    ("system", E, "n_gen_Q_outside_limits", "-", "无功越限的 PV/平衡机数（提示性）", "number of PV/slack generators outside their Q limits (informational)"),
    ("system", E, "flag_DS_above_63MVA", "-", "平衡机视在功率超过 63 MVA（IES134 提示性限值）", "slack apparent power above 63 MVA (IES134 informational limit)"),
    ("system", G, "GS1", "m3/h", "平衡气源供气量", "slack gas source supply"),
    ("system", G, "balance_max_node", "m3/h", "非平衡节点流量平衡最大残差", "largest node balance residual (non-slack nodes)"),
    ("system", G, "P_gauge_min", "kPa", "最低节点压力（表压）", "lowest node pressure (gauge)"),
    ("system", G, "P_gauge_max", "kPa", "最高节点压力（表压）", "highest node pressure (gauge)"),
    ("system", G, "load_total", "m3/h", "用气负荷合计（求解时的值）", "total gas demand as solved"),
    ("system", G, "supply_total", "m3/h", "供气合计（含平衡气源）", "total gas supply (incl. the slack)"),
    ("system", G, "n_laminar_pipes", "-", "雷诺数 < 2300 的有流管道数（提示性）", "number of flowing pipes with Re < 2300 (informational)"),
    ("system", G, "n_P_outside_200_400kPa", "-", "压力不在 200–400 kPa 的节点数（IES134 提示性限值）", "number of nodes outside 200-400 kPa (IES134 informational limit)"),
    ("system", G, "flag_GS1_above_8000", "-", "平衡气源超过 8000 m3/h（IES134 提示性限值）", "slack gas source above 8000 m3/h (IES134 informational limit)"),
    ("system", H, "HS1", "MW", "热网平衡热源出力（焓精确值）", "heat slack output (enthalpy-exact)"),
    ("system", H, "HS1_nodal", "MW", "热网平衡热源出力（原 Demo 节点公式，未计 H104 供水损耗）", "heat slack output by the legacy nodal formula (omits the H104 supply-side loss)"),
    ("system", H, "HS1_outlet_T", "degC", "平衡热源须提供的出口温度", "outlet temperature the slack station must produce"),
    ("system", H, "HS2", "MW", "固定热源出力合计（非平衡节点、非设备端口的热源，给定值；IES134 为 HS2）",
     "total output of the fixed heat sources (non-slack source nodes that are not device ports, given; IES134: HS2)"),
    ("system", H, "HS1_boiler", "MW", "派生控制 dc_ebm/dc_ebm_cap 下 HS1 站锅炉承担的热量（平衡热量减电锅炉增量）",
     "boiler share of the HS1 station heat under dc_ebm / dc_ebm_cap (slack heat minus the electric boilers' added heat)"),
    ("system", G, "GS2", "m3/h", "固定气源供气合计（非平衡节点、非 P2G 端口的给定供气）",
     "total supply of the fixed gas sources (given supply at non-slack nodes that are not P2G ports)"),
    ("system", H, "flag_HS1_above_50MW", "-", "平衡热源超过 50 MW（IES134 提示性限值）", "heat slack above 50 MW (IES134 informational limit)"),
    ("system", C, "CCHP_C_cold_slack", "MW", "冷网平衡量（由 CCHP 承担，焓精确值）", "cold slack output supplied by the CCHP (enthalpy-exact)"),
    ("system", H, "loss_ambient_supply", "MW", "供水管散热合计（物理值，水到环境的热流）", "total supply-pipe loss to ambient (physical, heat flow water -> ambient)"),
    ("system", H, "loss_ambient_return", "MW", "回水管散热合计（物理值，水到环境的热流）", "total return-pipe loss to ambient (physical, heat flow water -> ambient)"),
    ("system", H, "loss_ambient_total", "MW", "管网散热合计（供水+回水，物理值）", "total pipe loss to ambient, supply + return (physical)"),
    ("system", C, "loss_ambient_supply", "MW", "供水管水到环境的热流合计：冷网中正值表示获得冷量（环境比水冷），负值表示冷量损失",
     "total heat flow water -> ambient of the supply pipes: in a cold network a positive value is cooling GAINED (ambient "
     "colder than the water), a negative value is cooling lost"),
    ("system", C, "loss_ambient_return", "MW", "回水管水到环境的热流合计：冷网中正值表示获得冷量，负值表示冷量损失",
     "total heat flow water -> ambient of the return pipes: in a cold network a positive value is cooling gained, a "
     "negative value is cooling lost"),
    ("system", C, "loss_ambient_total", "MW", "供水+回水管水到环境的热流合计（冷网：正值为获得冷量）",
     "total heat flow water -> ambient, supply + return (cold network: positive = cooling gained)"),
    ("system", C, "cooling_loss_total", "MW", "冷网冷量损失合计（带符号）= -(loss_ambient_supply + loss_ambient_return)；正值为损失，负值为获得",
     "signed cooling loss of the cold network = -(loss_ambient_supply + loss_ambient_return): positive = lost, negative "
     "= gained"),
    ("system", HC, "loss_legacy_formula", "MW", "原 Demo 损耗公式合计（已知缺陷）", "total by the legacy loss formula (known defect)"),
    ("system", H, "balance", "MW", "能量平衡残差：热源 - 负荷 - (供水管散热 + 回水管散热)",
     "energy balance: source - load - (loss_ambient_supply + loss_ambient_return)"),
    ("system", C, "balance", "MW", "冷量平衡残差：冷源 - 冷负荷 + (loss_ambient_supply + loss_ambient_return)（水到环境的热流在冷网中是获得的冷量）",
     "cooling balance: source - load + (loss_ambient_supply + loss_ambient_return) (heat flowing from the water to the "
     "ambient is cooling gained by a cold network)"),
    ("system", HC, "Ts_min", "degC", "有流节点最低供水温度", "lowest supply temperature over flowing nodes"),
    ("system", HC, "Ts_max", "degC", "有流节点最高供水温度", "highest supply temperature over flowing nodes"),
    ("system", HC, "Tr_min", "degC", "有流节点最低回水温度", "lowest return temperature over flowing nodes"),
    ("system", HC, "Tr_max", "degC", "有流节点最高回水温度", "highest return temperature over flowing nodes"),
    ("system", HC, "n_reversed_pipes", "-", "流向与数据方向相反的管道数", "number of pipes flowing against their data orientation"),
    ("system", HC, "load_total", "MW", "负荷节点功率合计（节点恒等式）", "total power of the load nodes (nodal identities)"),
    ("system", HC, "source_total", "MW", "热源与平衡节点功率合计（节点恒等式）", "total power of the source and slack nodes (nodal identities)"),
    ("system", HC, "phi_load_total", "MW", "算例给定的负荷合计 sum(max(phi,0))（未计设备注入）", "total given load sum(max(phi, 0)) of the case (before device injections)"),
    # ------------------------------------------------------------------ convergence (element 'system')
    ("system", ALL4 + ("system",), "converged", "-", "是否收敛：1=是，0=否", "converged: 1 yes, 0 no"),
    ("system", ("electric", "gas"), "iterations", "-", "求解器迭代次数（iescore：牛顿迭代；legacy 气网：不动点迭代）",
     "solver iterations (iescore: Newton; legacy gas: fixed-point passes)"),
    ("system", HC + ("system",), "outer_iterations", "-", "外层迭代次数（热冷网：水力-热力交替；system：控制外环）",
     "outer iterations (heat/cold: hydraulic-thermal loop; system: control loop)"),
    ("system", HC, "newton_iterations", "-", "水力牛顿迭代次数合计", "hydraulic Newton iterations in total"),
    ("system", E, "max_mismatch", "p.u.", "最终功率不平衡量无穷范数", "final power mismatch, infinity norm"),
    ("system", G, "residual_balance_max", "m3/h", "节点流量平衡残差最大值", "largest node balance residual"),
    ("system", G, "residual_law_rel", "-", "管道压降方程相对残差最大值（相对平衡压力平方）", "largest relative pipe-law residual (relative to the slack pressure squared)"),
    ("system", HC, "residual_law_rel", "-", "管道水力方程相对残差最大值", "largest relative pipe hydraulic-law residual"),
    ("system", HC, "residual_continuity_max", "kg/s", "节点流量连续性残差最大值（有流节点）", "largest node continuity residual (flowing nodes)"),
    ("system", HC, "residual_mixing_max", "K", "供回水混合方程残差最大值（有流节点）", "largest supply/return mixing residual (flowing nodes)"),
    ("system", HC, "conform", "-", "iescore 自检通过：1=是，0=否（自检，非独立验证）", "iescore self-check passed: 1 yes, 0 no (a self-check, not an independent verification)"),
    ("system", G, "legacy_stop_error", "m3/h", "原 Demo 气网停止判据的最终误差 I_ERROR_G（相邻两次管道流量差的最大值）",
     "final error of the legacy gas stopping rule I_ERROR_G (largest change of a pipe flow between passes)"),
    ("system", G, "legacy_stop_tol", "m3/h", "原 Demo 气网停止判据容差 Tol_ERROR_G", "tolerance of the legacy gas stopping rule Tol_ERROR_G"),
    ("system", HC, "legacy_stop_error", "t/h", "原 Demo 热（冷）网停止判据的最终误差 MAX_mERROR（相邻两次管道流量差的最大值）",
     "final error of the legacy heat (cold) stopping rule MAX_mERROR (largest change of a pipe flow between iterations)"),
    ("system", HC, "legacy_stop_tol", "t/h", "原 Demo 热（冷）网停止判据容差 Tol_ERROR", "tolerance of the legacy heat (cold) stopping rule Tol_ERROR"),
    ("system", ALL4 + ("system",), "wall_time_s", "s", "求解耗时", "solve wall time"),
    ("system", ("system",), "wall_build_s", "s", "算例构建耗时", "case build wall time"),
    ("system", ALL4, "flag_iteration_cap", "-", "未收敛且达到迭代上限：1=是，0=否", "not converged and the iteration cap reached: 1 yes, 0 no"),
    ("system", HC, "fallback_used", "-", "使用了松弛阶梯：1=是，0=否", "relaxation ladder used: 1 yes, 0 no"),
    ("system", HC, "fallback_level", "-", "松弛阶梯层级：0=原策略，k=第 k 层，-1=各层均失败", "relaxation ladder level: 0 requested strategy, k level k, -1 every level failed"),
    ("system", HC, "n_pruned_nodes", "-", "被剪除的零流量节点数（MH1）", "number of zero-flow nodes pruned (MH1)"),
    ("system", HC, "flag_sink_slack", "-", "平衡节点吸收功率（作为汇）：1=是，0=否", "slack absorbs power (acts as a sink): 1 yes, 0 no"),
    ("system", H, "flag_dispatch_invalid", "-", "调度无效（HS1 < 0）：1=是，0=否", "invalid dispatch (HS1 < 0): 1 yes, 0 no"),
    ("system", E, "flag_promoted_slack", "-", "无在运平衡机，第一个 PV 母线升为平衡节点：1=是，0=否", "no in-service reference generator, the first PV bus took the slack role: 1 yes, 0 no"),
    ("system", E, "n_qlim_switched", "-", "因无功越限由 PV 转 PQ 的发电机数", "number of generators switched PV -> PQ at a Q limit"),
    ("system", ("system",), "flag_nonfinite", "-", "结果中无合理原因的非有限值个数（results_* 与 system 中 flag=nonfinite 的行数）",
     "number of non-finite results without a structural reason (rows flagged nonfinite in results_* and system)"),
    ("system", ("system",), "n_nonfinite_inputs", "-", "非有限的输入值个数（inputs 中 flag=nonfinite 的行数，与收敛无关）",
     "number of non-finite input values (rows flagged nonfinite in inputs, whatever the convergence state)"),
    ("system", ("system",), "flag_alternate_solution", "-",
     "引擎报告的非标准解分支：1=是（热网平衡节点作汇、调度无效 HS1<0、平衡机被替换），0=否；不是与参考解的比较",
     "the engine reports a non-standard solution branch: 1 yes (heat slack acting as a sink, invalid dispatch HS1 < 0, "
     "promoted electric slack), 0 no; not a comparison with a reference solution"),
    ("system", ("system",), "n_profile_mismatch", "-", "与算例声明的模型口径冲突的项数", "number of conflicts with the case's declared profile requirements"),
    # ------------------------------------------------------------------ inputs: network constants of a step (element 'system')
    ("system", HC, "Ts_set", "degC", "热源/平衡节点供水温度设定值", "supply temperature set point of the sources and the slack"),
    ("system", HC, "To", "degC", "负荷出口温度", "load outlet temperature"),
    ("system", HC, "Ta", "degC", "环境温度", "ambient temperature"),
    ("system", G, "P_slack", "kPa", "平衡气源压力设定值", "slack source pressure set point"),
    # ------------------------------------------------------------------ static voltage stability (opt-in --vsi)
    ("system", E, "smin_J", "-", "潮流雅可比矩阵 J 的最小奇异值（极坐标、|V| 导数，行 P(pv,pq) Q(pq)，标幺值）",
     "smallest singular value of the power-flow Jacobian J (polar, |V| derivatives, rows P(pv,pq) Q(pq), p.u.)"),
    ("system", E, "cond_J", "-", "潮流雅可比矩阵 J 的条件数（2-范数）", "condition number of the power-flow Jacobian J (2-norm)"),
    ("system", E, "smin_Jr", "-", "QV 降阶雅可比 Jr = J_QV - J_Qth J_Pth^-1 J_PV 的最小奇异值（2019 方法的 σmin(Jr)）",
     "smallest singular value of the reduced QV Jacobian Jr = J_QV - J_Qth J_Pth^-1 J_PV (sigma_min(Jr) of the 2019 "
     "method)"),
]

# table-specific entries (win over the generic entry of the same element_type / carrier / quantity)
# (table, element_type, carriers, quantity, unit, description_zh, description_en)
_TABLE_ENTRIES = [
    ("inputs", "node", E, "Pd", "MW", "母线有功负荷：算例给定值（设备端口母线为耦合与控制加入设备用电之前的值；求解时的值见 results_nodes 的 Pd）",
     "bus active load as given in the case (at a device port bus: before the coupling / control adds the device input; "
     "the as-solved value is 'Pd' in results_nodes)"),
    ("results_nodes", "node", E, "Pd", "MW", "设备端口母线求解时的有功负荷（含 EB/EC/P2G 等耦合设备用电，派生控制下随状态变化）",
     "active load as solved at a device port bus (includes the electric input of coupling devices EB / EC / P2G, which "
     "depends on the state under the derived controls)"),
    ("inputs", "node", G, "load", "m3/h", "节点用气负荷：算例给定值（设备端口节点为加入 CCHP/燃气锅炉用气之前的值；求解时的值见 results_nodes 的 load）",
     "node gas demand as given in the case (at a device port node: before the CCHP / gas boiler fuel is added; the "
     "as-solved value is 'load' in results_nodes)"),
    ("results_nodes", "node", G, "load", "m3/h", "设备端口节点求解时的用气负荷（含 CCHP、燃气锅炉用气）",
     "gas demand as solved at a device port node (includes CCHP and gas boiler fuel)"),
    ("inputs", "node", G, "supply", "m3/h", "非平衡节点的给定供气：算例给定值（P2G 端口节点为加入 P2G 产气之前的值）",
     "given supply of a non-slack node as given in the case (at a P2G port node: before the P2G gas is added)"),
    ("results_nodes", "node", G, "supply", "m3/h", "求解时的供气：平衡气源为求解值；P2G 端口节点为含 P2G 产气的值",
     "supply as solved: the slack source (solved) and P2G port nodes (including the P2G gas)"),
    ("inputs", "node", HC, "phi", "MW", "节点净需求：算例给定值（负荷为正，固定热源为负，平衡节点为 0；设备端口节点为扣除设备出力之前的值）",
     "node net demand as given in the case (load > 0, fixed source < 0, slack 0; at a device port node before the device "
     "output is subtracted)"),
    ("results_nodes", "node", HC, "phi", "MW", "设备端口节点求解时的净需求（负荷 - 固定热源 - 设备出力）",
     "net demand as solved at a device port node (load - fixed source - device output)"),
    ("inputs", "device", E, "Pg", "MW", "发电机有功给定值（算例中的值；耦合机组 CCHP 为耦合计算之前的值，求解值见 results_devices）",
     "generator active set point as given in the case (a coupling unit (CCHP): the case value before the coupling solve; "
     "the derived value is in results_devices)"),
    ("results_devices", "device", E, "Pg", "MW", "发电机有功出力：平衡机为求解值；耦合机组 CCHP 为由耦合计算得到的设定值",
     "generator active output: solved for the slack; for a coupling unit (CCHP) the set point derived from the coupling "
     "solve"),
    # convergence_history (per-iteration records, element_type 'system'); iteration 0 = the starting point / settings
    ("convergence_history", "system", E, "mismatch_inf", "p.u.", "该次迭代后的功率不平衡量无穷范数（迭代 0 为初值处）",
     "power mismatch infinity norm after the iteration (iteration 0: at the starting point)"),
    ("convergence_history", "system", E, "dV_inf", "p.u.", "该次迭代中母线复电压变化的最大模值", "largest change of a complex bus voltage in the iteration"),
    ("convergence_history", "system", G, "residual_balance_max", "m3/h", "该次迭代后节点流量平衡残差最大值（迭代 0 为线性初值处）",
     "largest node balance residual after the iteration (iteration 0: the linear initial guess)"),
    ("convergence_history", "system", G, "residual_law_rel", "-", "该次迭代后管道压降方程相对残差最大值（相对平衡压力平方）",
     "largest relative pipe-law residual after the iteration (relative to the slack pressure squared)"),
    ("convergence_history", "system", G, "residual_norm", "-", "求解器的合并残差 max(平衡残差/流量尺度, 压降残差/平衡压力平方)（线搜索所用的范数）",
     "the solver's merit norm max(balance / flow scale, law / slack pressure squared) used by its line search"),
    ("convergence_history", "system", G, "df_inf", "m3/h", "该次迭代中管道流量变化的最大值", "largest change of a pipe flow in the iteration"),
    ("convergence_history", "system", HC, "dq_inf", "kg/s", "外层迭代的不动点残差：节点取水量变化 |q_new - q| 的最大值（有流非平衡节点）",
     "fixed-point residual of the outer iteration: largest |q_new - q| of the node withdrawals (active non-slack nodes)"),
    ("convergence_history", "system", HC, "dT_inf", "K", "外层迭代中供回水节点温度变化的最大值", "largest change of a supply / return node temperature in the outer iteration"),
    ("convergence_history", "system", HC, "hydraulic_newton_iterations", "-", "该次外层迭代内的水力牛顿迭代次数",
     "hydraulic Newton iterations inside the outer iteration"),
    ("convergence_history", "system", HC, "stage_anderson", "-", "该次求解调用的 Anderson 加速深度（迭代 0 行，0=不加速）",
     "Anderson acceleration depth of the solver call (iteration-0 row; 0 = none)"),
    ("convergence_history", "system", HC, "stage_relax", "-", "该次求解调用的外层松弛因子（迭代 0 行）", "outer relaxation factor of the solver call (iteration-0 row)"),
]

# network constants (networks.csv; element_type 'network')
_NETWORK = [
    (E, "baseMVA", "MVA", "系统基准容量", "system base MVA"),
    (G, "P_slack", "kPa", "平衡气源压力（按给定口径）", "slack source pressure (as given)"),
    (G, "rho", "kg/m3", "标准状态燃气密度", "gas density at standard state"),
    (G, "nu", "m2/s", "燃气运动黏度", "gas kinematic viscosity"),
    (G, "rough_mm", "mm", "管道粗糙度", "pipe roughness"),
    (G, "T", "K", "燃气温度", "gas temperature"),
    (G, "T0", "K", "标准状态温度", "standard-state temperature"),
    (G, "Z", "-", "压缩因子", "compressibility factor"),
    (G, "P_atm", "kPa", "大气压（绝对压力口径时使用）", "atmospheric pressure (used with the absolute pressure basis)"),
    (HC, "Ts_set", "degC", "热源/平衡节点供水温度设定值", "supply temperature set point of the sources and the slack"),
    (HC, "To", "degC", "负荷出口温度", "load outlet temperature"),
    (HC, "Ta", "degC", "环境温度", "ambient temperature"),
    (HC, "cp", "kJ/(kg K)", "水的比热容", "specific heat of water"),
    (HC, "rho", "kg/m3", "水的密度", "water density"),
    (HC, "rough_mm", "mm", "管道粗糙度", "pipe roughness"),
    (HC, "alpha", "-", "局部阻力系数（乘在沿程阻力上）", "local-loss factor (multiplies the friction resistance)"),
    (HC, "mass_factor", "-", "温降指数中的流量换算系数（1=精确；legacy 3.6*0.278）", "mass factor of the temperature-drop exponent (1 exact; legacy 3.6*0.278)"),
    (HC, "sink_slack_Tr", "degC", "平衡节点作汇时的回水温度", "return temperature of a slack acting as a sink"),
    (HC, "nu", "m2/s", "水的运动黏度（雷诺数相关摩擦模型）", "water kinematic viscosity (Reynolds-dependent friction laws)"),
]

# topology columns (nodes / branches / devices tables; carrier '*')
_COLUMNS = {
    "nodes": [("node", "kind", "-", "节点类别：bus/gas_node/heat_node/cold_node", "node kind: bus / gas_node / heat_node / cold_node"),
              ("node", "number", "-", "电网为 MATPOWER 母线编号，其余为 1 起的节点序号", "MATPOWER bus number (electric) or 1-based node index"),
              ("node", "role", "-", "结构角色：电网 PQ/PV/REF/NONE（输入母线类型），其余 slack/node", "structural role: electric PQ/PV/REF/NONE (input bus type), others slack/node"),
              ("node", "is_slack", "-", "平衡节点：1=是，0=否", "slack node: 1 yes, 0 no"),
              ("node", "base_kV", "kV", "母线基准电压", "bus base voltage"),
              ("node", "Vmax_pu", "p.u.", "电压上限", "voltage upper limit"),
              ("node", "Vmin_pu", "p.u.", "电压下限", "voltage lower limit"),
              ("node", "Gs_MW", "MW", "母线并联电导（1 p.u. 电压下）", "bus shunt conductance at 1 p.u."),
              ("node", "Bs_Mvar", "Mvar", "母线并联电纳（1 p.u. 电压下）", "bus shunt susceptance at 1 p.u.")],
    "branches": [("branch", "kind", "-", "支路类别：line/transformer/pipe", "branch kind: line / transformer / pipe"),
                 ("branch", "from_element_id", "-", "首端节点标签（数据方向）", "from node label (data orientation)"),
                 ("branch", "to_element_id", "-", "末端节点标签（数据方向）", "to node label (data orientation)"),
                 ("branch", "in_service", "-", "投运：1=是，0=否", "in service: 1 yes, 0 no"),
                 ("branch", "length_m", "m", "管道长度；电力线路长度仅在加载参考额定值覆盖时给出（见 meta topology.branch_overlay）",
                  "pipe length; electric line length only with a reference-rating overlay (meta topology.branch_overlay)"),
                 ("branch", "diameter_mm", "mm", "管道内径", "pipe inner diameter"),
                 ("branch", "roughness_mm", "mm", "管道粗糙度", "pipe roughness"),
                 ("branch", "U_W_m2K", "W/(m2 K)", "管道单位外表面积传热系数", "pipe heat transfer coefficient per surface area"),
                 ("branch", "K_fixed_Pa_s2_kg2", "Pa/(kg/s)2", "固定阻力系数（fixed_K 摩擦模型）", "fixed pipe resistance (friction law fixed_K)"),
                 ("branch", "r_pu", "p.u.", "支路电阻", "branch resistance"),
                 ("branch", "x_pu", "p.u.", "支路电抗", "branch reactance"),
                 ("branch", "b_pu", "p.u.", "支路总充电电纳", "total line charging susceptance"),
                 ("branch", "rate_a_MVA", "MVA", "算例电网数据中的长期额定容量 RATE_A；0 表示算例未给出（不是不限）",
                  "long-term rating RATE_A of the case's electric data; 0 = not given in the case data (not 'unlimited')"),
                 ("branch", "rate_ref_MVA", "MVA", "外部参考额定容量（可选覆盖，来源见 meta topology.branch_overlay，例如 IES134 论文表 B1）；空=未提供。线路负载率 = S_max / rate_ref_MVA",
                  "reference rating from an external source (opt-in overlay, source in meta topology.branch_overlay, e.g. the "
                  "IES134 paper's Table B1); empty = not given.  Line loading = S_max / rate_ref_MVA"),
                 ("branch", "tap_ratio", "-", "变比（0 表示 1）", "off-nominal tap ratio (0 means 1)"),
                 ("branch", "shift_deg", "deg", "移相角", "phase shift angle")],
    "devices": [("device", "kind", "-", "设备类别：generator/WT/PV/ES/CCHP/P2G/EB/GB/TS/EC", "device kind: generator / WT / PV / ES / CCHP / P2G / EB / GB / TS / EC"),
                ("device", "record", "-", "记录类型：port=连接端口，parameter=参数", "record type: port (connection) or parameter"),
                ("device", "node_element_id", "-", "端口所连节点标签", "label of the node the port connects to"),
                ("device", "direction", "-", "端口功率方向：in=从网络取，out=向网络送，bidirectional=双向",
                 "power direction at the port: in (drawn from the network), out (fed to it), bidirectional")],
}


def _build_table():
    cat = {}
    for table, et, carriers, q, unit, zh, en in _TABLE_ENTRIES:
        for c in carriers:
            cat[(table, et, c, q)] = (unit, zh, en)
    return cat


def _build():
    cat = {}
    for et, carriers, q, unit, zh, en in _ENTRIES:
        for c in carriers:
            cat[(et, c, q)] = (unit, zh, en)
    for carriers, q, unit, zh, en in _NETWORK:
        for c in carriers:
            cat[("network", c, q)] = (unit, zh, en)
    for table, cols in _COLUMNS.items():
        for et, q, unit, zh, en in cols:
            cat[(f"column:{table}", "*", q)] = (unit, zh, en)
    return cat


CATALOG = _build()
TABLE_CATALOG = _build_table()


def lookup(element_type: str, carrier: str, quantity: str, extra: dict | None = None, table: str | None = None):
    """(unit, description_zh, description_en) or None.  Order: the adapter's extra entries ((table, element_type,
    carrier, quantity) before (element_type, carrier, quantity)), the table-specific catalog, the generic catalog."""
    key = (element_type, carrier, quantity)
    if extra:
        if table is not None and (table,) + key in extra:
            return extra[(table,) + key]
        if key in extra:
            return extra[key]
    if table is not None and (table,) + key in TABLE_CATALOG:
        return TABLE_CATALOG[(table,) + key]
    return CATALOG.get(key)


def topology_column_rows() -> list:
    """Dictionary rows of the topology columns: (table, element_type, carrier, quantity, unit, source_kind, zh, en)."""
    out = []
    for table, cols in _COLUMNS.items():
        for et, q, unit, zh, en in cols:
            out.append((table, et, "*", q, unit, "input", zh, en))
    return out
