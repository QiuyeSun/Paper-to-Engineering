# Windows 11 部署测试记录（2026-12-03）

按公开仓库 Paper-to-Engineering 的部署页（`#/deploy`）与 README，以“新用户”的身份在一台 Windows 11 机器上从零部署，记录每一步的结果、发现的问题与修复。

- 机器：Windows 11，中文区域设置（系统代码页 936 / GBK），PowerShell 5.1，普通用户权限。
- 起点：公开仓库 `main`（995f327），只用用户级工具；测试目录 `%USERPROFILE%\p2e-test-20261203`。
- 配置：`compute.mode = local`、`mineru.mode = api`、`solve.mode = local`，不填任何密钥。
- 文中路径一律写成 `%USERPROFILE%`，不含个人信息与密钥。

## 一、第一轮：按公开版原样执行

| 步骤 | 命令（部署页 Windows 页签） | 结果 |
|---|---|---|
| 1 获取源码 | `git clone https://github.com/QiuyeSun/Paper-to-Engineering.git` | 成功。部署页未提示需要先安装 Git / Python / Node.js。 |
| 2 Python 环境 | `python -m venv .venv`；`.venv\Scripts\Activate.ps1` | **失败**：PowerShell 默认执行策略 Restricted，`Activate.ps1` 被拒绝（“在此系统上禁止运行脚本”）；同样会挡住 `npm.ps1`。 |
| 2 依赖 | `pip install numpy scipy …` | 成功，但缺 `pyyaml`，根目录 `pytest` 有 8 个收集错误。 |
| 3 智能体命令行 | `npm install -g @openai/codex @anthropic-ai/claude-code` | 成功（需先放开执行策略）。Node.js LTS 在 winget 上只有整机安装包。 |
| 4 算例包 | 部署页只写“从 MCP 页下载” | 没有可复制的命令，也没提方法库 `solver/library`，工程求解页无方法可选。 |
| 5 配置 | `Copy-Item studio\web\config.example.json studio\web\config.json` | 示例中 `solve.mode` 为 `ssh`，本机部署下工程求解会去连接不存在的主机。 |
| 6 启动 | `python -m studio.web.server --root .\p2e_data --port 8780 …` | 成功，各页面与接口返回 200；启动提示的网址是旧版 `/`，不是 `/v2/`。 |
| 测试 | `python -m pytest -q` | 根目录 16 failed / 1475 passed；`studio` 测试 6 failed + 40 errors。 |

第一轮发现的根因：

1. **中文 Windows 默认 GBK**：大量 `read_text()` / `write_text()` 未指定编码，读写 UTF-8 文件时报 `UnicodeDecodeError`（任务编排、上传、测试夹具都受影响）。
2. **npm 的 `.cmd` 包装脚本**：`codex.cmd` / `claude.cmd` 经 `cmd.exe` 转发时，多行参数在第一个换行处被截断，提示词只剩第一行。
3. **路径分隔符**：`str(p.relative_to(root))` 在 Windows 上得到反斜杠，导致图片路径、补充材料清单与扣留文件名单对不上——其中扣留名单对不上会让作者代码进入盲复现层。
4. **Git Bash 位置**：只在固定目录找 `bash.exe`，用户级安装的 Git（`%LOCALAPPDATA%\Programs\Git`）找不到。
5. **工程求解的辅助命令**写死 `python3`，Windows 上没有这个命令。
6. **密钥文件检测**只认 POSIX 路径，`C:\…` 形式的路径会被当作普通值。

## 二、MCP 服务包（p2e-mcp）

从 Paper-to-Engineering-MCP 的最新发布下载 `p2e-mcp.zip`，分别用 venv（`py -m venv` + `pip install ".[exec]"`）和 `uv tool install` 安装，再用官方 `mcp` Python SDK 的 stdio 客户端列工具并逐个调用。

| 调用 | 公开版结果 | 根因 |
|---|---|---|
| 列工具 | 正常 | — |
| `run_ies134_powerflow` | **卡死** | 在工具工作线程中首次加载 scipy 的 BLAS DLL，同时 stdio 读线程阻塞在标准输入上，Windows 下互锁。 |
| `run_class_baseline` | 300 s 超时 | 沙箱子进程继承了 MCP 的标准输入管道，一直等输入。 |
| 同上（修复标准输入后） | “未能运行，返回码 0” | 子进程按 GBK 写 `out.json`，父进程按 UTF-8 读。 |

修复后（venv 与 uv 两种安装都验证过）：潮流 V_min = 0.9757（N129），`run_method` 正常（约 8 s），`run_class_baseline power_flow.distribution` 正常（约 1.3 s）。

## 三、修复内容

- `studio/compat.py`：新增 `ensure_utf8_mode()`，网页服务在 Windows 上若未开启 UTF-8 模式，就以 `python -X utf8` 重启自身；新增 `cli_argv()`，识别 npm 的 `.cmd` 包装脚本，直接调用其中的 `node` + 脚本（或原生 `.exe`），绕过 `cmd.exe`；`bash()` 增加从 `git` 所在目录推出 `bin\bash.exe` 与用户级安装位置。
- `studio/web/server.py`：启动时调用 `ensure_utf8_mode()`；启动提示网址改为 `/v2/`。
- `studio/batch/orchestrator.py`：调用 Claude Code / Codex 时使用 `cli_argv()`；相对路径统一 `as_posix()`。
- `studio/batch/scorer.py`、`stage_supplied.py`、`studio/web/uploads.py`：相对路径统一 `as_posix()`。
- `studio/solve/runner.py`、`turns.py`：本机模式下辅助命令使用当前解释器（`sys.executable`），不再写死 `python3`。
- `studio/web/tools/export_snapshot.py`、`build_mcp_bundle.py`：密钥文件路径检测识别 `C:\…` 与 `\\server\…`。
- `studio/web/config.example.json`：`solve.mode` 默认 `local`，主机名改为占位名。
- `studio/mcp/server.py`：stdio 模式启动前在主线程预加载 numpy / scipy 与 IES134 引擎。
- `studio/mcp/execution.py`：沙箱子进程 `stdin=DEVNULL`、按 UTF-8 解码输出，并在 Windows 上补齐 `USERPROFILE`、`TEMP`、`SYSTEMROOT`、`PYTHONUTF8=1` 等必要环境变量；`exec_drivers/baseline_driver.py` 按 UTF-8 写结果。
- `paperflow/app/tests`：沙箱执行步骤在 Windows 上按设计拒绝运行，相应测试在 Windows 上跳过。
- 部署页与 README：
  - 第 1 步先用 `winget install Git.Git Python.Python.3.11 OpenJS.NodeJS.LTS` 安装前置工具；
  - 第 2 步用 `py -m venv`，加入 `Set-ExecutionPolicy -Scope Process RemoteSigned -Force` 与 `$env:PYTHONUTF8 = "1"`，依赖补上 `pyyaml`，并说明后续步骤都在同一个已激活的窗口中执行；
  - 第 4 步改为“放入 IES134 算例包与方法库”，给出下载 `p2e-mcp.zip` 并复制 `data\kit\ies134` 与 `data\solver\library` 的完整命令；
  - 第 5 步说明示例已按本机部署设置；
  - 去掉 Windows 页签上的“待测试”，常见问题中新增“Windows 上怎样安装 MCP 服务？”；
  - 修正窄屏（390 px）下步骤卡片被长命令撑出屏幕、检查清单文字被拆成多列的问题。
- 新增测试：`studio/web/tests/test_windows_compat.py`（14 项）、`studio/mcp/tests/test_mcp_windows.py`（4 项）。

## 四、第二轮：新用户全流程复测

在一个新目录 `%USERPROFILE%\p2e-test-20261203\fresh` 中重新克隆公开仓库，叠加上述修复文件（模拟下一次公开发布），执行策略保持系统默认 Restricted，逐条执行新版部署页的 Windows 命令：

| 步骤 | 结果 |
|---|---|
| 1 `winget install …`（多个包一次安装）+ `git clone` | 成功（已安装的包自动跳过）。 |
| 2 `py -m venv .venv` → `Set-ExecutionPolicy -Scope Process …` → `Activate.ps1` → `$env:PYTHONUTF8 = "1"` → `pip install …` | 成功。 |
| 3 `npm install -g @openai/codex @anthropic-ai/claude-code` | 成功（codex 0.173.0 / claude 2.1.335）。未登录，未做真实智能体调用。 |
| 4 下载 `p2e-mcp.zip`，复制算例包与方法库 | 成功（ies134 9 项，方法库就位）。 |
| 5 复制示例配置 | 成功：compute / mineru / solve = local / api / local。 |
| 6 启动网页服务（端口 8797） | 成功；`/v2/`、`/v2/app.js`、`/api/health`、`/api/config`、`/api/v2/papers`、`/api/v2/meta`、`/api/cases`、`/api/solve`、`/api/jobs` 均返回 200。 |
| 不设 `PYTHONUTF8` 直接启动 | 服务自动以 `-X utf8` 重启，接口均正常。 |
| 提交一个 Markdown 论文任务（选 Codex 模型） | 解析、建任务、派发、跟踪均正常，编排器经 `node` 调起 Codex；因 Codex 未登录返回 401 而结束——符合预期。日志按设计封存在 `%USERPROFILE%\ai4r-batch-sealed`。 |

测试（`PYTHONUTF8=1`）：

| 测试集 | 结果 |
|---|---|
| `studio/web/tests studio/solve/tests` | 204 passed / 5 skipped / 1 failed。唯一失败项检查 `config.example.json` 的主机名占位，复测时示例配置沿用了公开版旧文件（公开版由发布流程从内部版本生成），重新发布后即通过。第一轮为 6 failed + 40 errors。 |
| `studio/batch/tests` | 33 项全部跳过（需要完整 IES134 参考结果，公开包不含），无失败。 |
| 根目录 `python -m pytest -q` | 9 failed / 1470 passed / 701 skipped（约 4 分 47 秒）。第一轮为 16 failed。剩余 9 项见第五节，均与 Windows 无关。 |

## 五、仍存在的问题（未修）

- 根目录测试中有 6 项在 macOS 上的公开版克隆里同样失败（`test_repo_layout` ×2、`test_s6_policy`、`test_validate_cases` ×2、`test_repro_blind` 的 policy.yaml），是公开版筛掉研究目录后的测试残留，与 Windows 无关。
- 把虚拟环境建在仓库内（`.venv`）时，`paperflow.repro` 的读取白名单会把 `.venv` 判为“打开仓库”，有 3 项研究工具包测试失败（macOS 上同样复现）。只影响研究工具包，不影响网页平台；把虚拟环境建在仓库外即可避开。
- 未登录 Codex / Claude Code 时，任务失败只显示通用的“准备失败”提示，没有指出是登录问题。
- 「MCP 接入」页本身的命令仍只有 macOS / Linux 写法（Windows 写法已放在部署页常见问题中）。
- MCP 输出中会显示沙箱解释器的本机路径。
- MCP 修复需要重新打包并发布 `p2e-mcp.zip` 才能被新用户拿到。
