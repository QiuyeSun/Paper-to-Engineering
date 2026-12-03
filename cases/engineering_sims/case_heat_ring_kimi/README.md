# 环状热网断管：流向自适应能流计算的仿真验证

对应工程案例 `case_heat_ring_kimi`。验证求解答案推荐的“事故图预处理 + 有符号活动方程 + 自适应 LM + 原方程验收”方案。

## 系统
Barry Island 电–热综合能源系统（Liu 等，Applied Energy 2016，CC BY 4.0 公开算例）：
32 节点、32 管段、含 1 个环的供回水热网，9 母线 11 kV 电网，3 台 CHP。
逐一断开环上 10 根管段（供回水同时退出），连同正常工况共 11 个工况。

## 主要假设
- 环境温度 10 ℃（原文未给）；摩阻按完全粗糙区公式取常数，不计局部阻力；泵功率不计。
- 热源出口 70 ℃、用户出口 30 ℃；热源节点按源注入与管道来流完全混合计算。
- 变压器 1 MVA 基准 z=0.012 p.u.、X/R=15、变比 11/11.5；电缆不计并联电容。
- 断管后无负荷的死端节点无流动，温度按环境温度处理（事故图预处理识别）。
- 全部假设见 `results.json` 的 `assumptions_zh`。

## 方法与对照
- 所提方法：电–热统一残差；每根管只保留实际出流端的温度方程，流向变号后重建方程与雅可比（Tang 和 Huang 2019）；
  连续自适应 LM 阻尼与拒绝步规则（Huang 等 2023）；近零流管段（|m|<0.05 kg/s）在 LM 停滞时翻转活动方向；
  每个工况试 3 组初值：事故前解投影热启动 W、质量可行冷启动 C、全部流量 +1 kg/s 的平坦初值 F。
- 对照：按事故前流向固定上游关系的电–热交替迭代（问题中的现用做法）；不更新流向的 NR；更新流向但无阻尼的 NR。
- 验收：未缩放原方程的质量、环压降、温度方程、电网功率残差，全网能量平衡，热源流量为正，多初值解一致。

## 运行
```bash
pip install -r requirements.txt
python sim.py      # 约 2 s，重写 results.json 与 figures/
```

## 结果
| 指标 | 数值 |
|---|---|
| 所提方法有效收敛（11 工况 × 3 初值） | 33/33 |
| 无阻尼有符号 NR / 不更新流向的 NR | 32/33 / 11/33 |
| 迭代次数中位数（所提方法 / 无阻尼 NR） | 8 / 4 |
| 出现流向反转的断管工况 | 8 个，最多 5 根管反转（断开管 12） |
| 交替迭代在反转工况 | 未收敛 7、错误解 1、正确 0 |
| 断管后最低用户供水温度 | 67.9 ℃ |

![收敛过程](figures/convergence.png)
![断管前后环上管段流量与供水温度](figures/outage_flows_temps.png)

## 结论
固定流向的交替迭代在出现反转的断管工况中无法求解或停在错误解，复现了问题描述的现象。
按实际流向重建温度方程的统一求解在全部工况、全部初值下收敛到通过原方程验收的同一物理解。
本算例中起决定作用的是有符号活动方程和事故图预处理；LM 阻尼在 1 次平坦初值运行中避免了无阻尼 NR 的不收敛，代价是迭代次数增加。
结论基于公开算例与所列假设，实际园区需用本站拓扑与参数复核。

## 来源与致谢
- 算例数据：X. Liu, J. Wu, N. Jenkins, A. Bagdanavicius, Combined analysis of electricity and heat networks,
  Applied Energy 162 (2016) 1238–1250, doi:10.1016/j.apenergy.2015.01.102（CC BY 4.0）。
- 方法：W. Tang, S. Huang, Load flow analysis of district heating systems by a Newton-Raphson method, IEEE EI2 2019；
  Y. Huang 等, Damping technique empowered robust energy flow calculation for integrated energy systems, Applied Energy 343 (2023) 121168。
  实现参考了平台对这两篇论文的复现（Apache-2.0），本目录代码为独立编写。
