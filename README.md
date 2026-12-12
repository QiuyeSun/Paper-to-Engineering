# Paper-to-Engineering (p2e)

**从论文到应用：大语言模型驱动的多智能体电力系统自主分析框架**
*Paper-to-Engineering: An LLM-Based Agentic AI Framework for Autonomous Power System Analysis*

Which published algorithm fits a particular power system? Paper-to-Engineering approaches that question in three steps. It reproduces the method on the paper's own case, checks its assumptions against the target network, and compares applicable methods under the same operating conditions. The aim is to explain when an algorithm works and what evidence supports choosing it.

Paper-to-Engineering 依据工程目标与约束从文献库检索候选算法，在各自的原论文算例上复现核验，再迁移到目标系统（IES134 电–气–热–冷综合能源系统）在相同工况下比较单一算法与组合方案，最后给出推荐方案、选用依据与适用条件。

- **在线演示**：魔搭创空间 <https://modelscope.cn/studios/IES134/IES134>（网页版只使用访客自己的模型 API Key 与 MinerU Key）
- **MCP 服务**：<https://github.com/QiuyeSun/Paper-to-Engineering-MCP>（`p2e-mcp`，把方法库、类别基准与 IES134 算例和计算引擎接入自己的大模型智能体）

## 框架

| 环节 | 做什么 |
|---|---|
| 候选检索 | 先查已复现的方法库，再查本地文献库与 Web of Science 固定检索池，仍不足时联网检索、索取全文 |
| 原算例复现与核验 | 信息逐级开放：A 隐去原文结果独立复现 → B 开放原文结果 → C 补充有来源的算例条件；记录首次通过核验的层级、补充内容与依据 |
| 跨算例迁移 | 依据算法假设（网络类型、设备、耦合关系、边界条件）判别能否用于 IES134；适用的方法在相同拓扑、负荷与停止条件下与同类基线比较 |
| 推荐方案 | 列出各方法在哪些工况有效、哪些条件会失败，给出推荐与组合改进建议 |

### 三阶段与七智能体

| 阶段 | 智能体 | 做什么 |
|---|---|---|
| 统筹 | 目标解析、任务统筹 | 把问题整理成对象、条件、限值和评价标准；分解任务、安排先后，校验未通过时决定返工范围 |
| 执行 | 环境诊断、算法生成、约束映射 | 检查运行环境；由文献机理生成算法和代码；把变量、边界和约束对应到目标系统 |
| 校验 | 合规校验、算法迁移 | 独立重跑并做四级评价（任务与模型、算法、数值、物理）；在目标系统上计算 |

论文页把原图与复现图逐一对照。图中数值由所附代码算出，代码在各论文下载包的 `refined/` 目录；图注写明“部分参数经标定”的，表示论文未给出的参数经过标定。

## 本地部署

网页服务只用 Python 标准库（3.10 及以上），前端为原生 HTML/CSS/JS，不依赖 CDN。

```bash
git clone https://github.com/QiuyeSun/Paper-to-Engineering.git
cd Paper-to-Engineering

# 复现与迁移代码所需的科学计算库（建议独立环境）
python3 -m venv .venv && source .venv/bin/activate
pip install numpy scipy pandas matplotlib networkx numba pandapower cvxpy highspy sympy pyyaml latex2mathml

# 智能体命令行工具（任选）：Codex CLI 用本机已登录的账号；Claude Code 通过各厂商的 Anthropic 兼容接口
npm install -g @openai/codex && codex login
npm install -g @anthropic-ai/claude-code

# IES134 算例包与方法库：随 MCP 服务包发布（MCP 仓库 Releases 或网页「MCP 接入」页）
curl -LO https://github.com/QiuyeSun/Paper-to-Engineering-MCP/releases/latest/download/p2e-mcp.zip
unzip p2e-mcp.zip -d ./_p2e_mcp
mkdir -p p2e_data/kit p2e_data/solver
cp -R ./_p2e_mcp/p2e-mcp/data/kit/ies134 p2e_data/kit/
cp -R ./_p2e_mcp/p2e-mcp/data/solver/library p2e_data/solver/

# 配置
cp studio/web/config.example.json studio/web/config.json     # compute.mode 与 solve.mode = local，mineru.mode = api 或 local

# 启动，浏览器打开 http://127.0.0.1:8780/v2/
python3 -m studio.web.server --root ./p2e_data --port 8780 --config studio/web/config.json
```

- 在本机（127.0.0.1）访问时可选「Codex CLI（本地部署）」与本地 MinerU；局域网或经反向代理访问的用户按网页版处理，需填写自己的 Key。
- 配置文件里不写任何密钥：模型 API Key 与 MinerU Key 在网页上随任务提交，只保存在服务进程内存中。
- Windows 11（PowerShell）：先 `winget install Git.Git Python.Python.3.11 OpenJS.NodeJS.LTS`（Git for Windows 自带的 Git Bash 用于运行智能体命令行），重新打开 PowerShell 后按下面的顺序执行；网页服务启动时自动切换到 UTF-8。也可在 WSL 2 中按上述 macOS / Linux 步骤部署。

```powershell
git clone https://github.com/QiuyeSun/Paper-to-Engineering.git
cd Paper-to-Engineering
py -m venv .venv
Set-ExecutionPolicy -Scope Process RemoteSigned -Force      # 允许本窗口运行激活脚本与 npm
.venv\Scripts\Activate.ps1
$env:PYTHONUTF8 = "1"
pip install numpy scipy pandas matplotlib networkx numba pandapower cvxpy highspy sympy pyyaml latex2mathml
npm install -g @openai/codex @anthropic-ai/claude-code    # 任选；Codex CLI 再运行 codex login
Invoke-WebRequest https://github.com/QiuyeSun/Paper-to-Engineering-MCP/releases/latest/download/p2e-mcp.zip -OutFile p2e-mcp.zip
Expand-Archive p2e-mcp.zip -DestinationPath .\_p2e_mcp
New-Item -ItemType Directory -Force p2e_data\kit, p2e_data\solver | Out-Null
Copy-Item -Recurse .\_p2e_mcp\p2e-mcp\data\kit\ies134 p2e_data\kit\
Copy-Item -Recurse .\_p2e_mcp\p2e-mcp\data\solver\library p2e_data\solver\
Copy-Item studio\web\config.example.json studio\web\config.json
python -m studio.web.server --root .\p2e_data --port 8780 --config studio\web\config.json
```

- 更详细的说明见网页「本地部署」页（`#/deploy`）与 [`studio/web/README.md`](studio/web/README.md)。

## 目录

| 目录 | 内容 |
|---|---|
| `studio/web/` | 网页服务与前端（工作台、总览、论文库、算法库、工程模型库、MCP 接入、本地部署、评测规则） |
| `studio/batch/` | 复现编排器（逐级开放信息的复现层级、评分、IES134 迁移）与逐图精修、来源审查 |
| `studio/solve/` | 工程问题求解（七智能体：检索、精读、建模、计算与四级评价） |
| `studio/mcp/` | MCP 服务源码（独立分发见 Paper-to-Engineering-MCP） |
| `iescore/`, `evaluator/`, `ies134/`, `cases/` | IES134 纯 Python 计算引擎、独立残差评估、算例登记与核验门限 |
| `paperflow/`, `methods/`, `adapters/` | 论文到仿真的流水线、已登记的方法、外部求解器适配 |
| `docs/TOOLKIT_README.md` | IES134 工具链（引擎、登记、研究编排器）的完整说明 |

## 引用

IES134 算例与数据集出自孙秋野等，综合能源仿真系统及其多场景数据集构建策略和案例，电力系统自动化，2026，DOI 10.7500/AEPS20250627005。使用其数据或结果时欢迎引用该文：

```
[1]孙秋野,王晶宇,胡旭光,等.综合能源仿真系统及其多场景数据集构建策略和案例[J/OL].电力系统自动化,1-34[2026-11-29].https://link.cnki.net/urlid/32.1180.TP.20260303.1814.004.
```

## 许可

平台代码采用 Apache License 2.0（[`LICENSE`](LICENSE)）。第三方数据与代码按各自条款随附，见 [`NOTICE`](NOTICE) 与 [`RELEASE_LICENSING.yaml`](RELEASE_LICENSING.yaml)。
