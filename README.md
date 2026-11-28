# Paper-to-Engineering

面向电力工程问题的算法优选多智能体框架，以潮流计算为例。

Which published algorithm fits a particular power system? Paper-to-Engineering approaches that question in three steps. It reproduces the method on the paper’s own case, checks its assumptions against the target network, and compares applicable methods under the same operating conditions. The aim is to explain when an algorithm works and what evidence supports choosing it.

## Reproduce a method locally

The companion MCP repository is the distribution point for the local Model Context Protocol server, its data bundle, and setup instructions. The full research platform is reserved for a future release in this repository.

[Paper-to-Engineering MCP](https://github.com/QiuyeSun/Paper-to-Engineering-MCP)

## 研究流程

1. **原算例复现**　提取方法与输入条件，先独立计算，再按需要逐级开放原文结果和补充条件，记录首次通过核验的信息层级。
2. **跨算例验证**　核对算法假设与目标系统的边界条件，在相同工况下比较基线和候选方法，并检查网络方程或守恒关系。
3. **工程选用**　结合目标、约束和反例工况，报告推荐方法、适用条件，以及需要进一步核验的结果。
