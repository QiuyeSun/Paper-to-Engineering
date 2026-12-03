# Paper-to-Engineering 网页平台 · 论文复现、工程迁移与 IES134 验证

面向老师演示与录屏的网页：拖入论文 PDF + 提示词 → 三层复现阶梯（盲复现 → 参考目标 → 补充条件）→ 主张核验 → IES134 横向对比。
后端只用 Python 标准库，前端为原生 HTML/CSS/JS，**不依赖任何 CDN**（离线、国内网络均可用）。

A stdlib-only web server plus a vanilla single-page app for the AI4R-IES134 batch: upload a paper, follow the
reproduction ladder live, and browse per-paper results, claim checks and IES134 comparisons.

## 运行 / Run

```bash
cd ai4r-ies134-batch                       # worktree root (contains studio/)
PY=python3

# 1) 演示数据（开发、录屏预览用；页面顶部会显示“演示数据”横幅）
$PY studio/web/fixtures/make_fixtures.py /private/tmp/ai4r_demo_root
$PY -m studio.web.server --root /private/tmp/ai4r_demo_root --port 8765
# open http://127.0.0.1:8765/

# 2) 真实批处理结果（本地镜像）
cp studio/web/config.example.json studio/web/config.json      # then edit
$PY studio/web/sync.py --root ../batch_runs --loop 60 &        # mirror results from the compute server
$PY -m studio.web.server --root ../batch_runs --port 8765 --config studio/web/config.json

# tests
$PY -m pytest -q studio/web/tests          # or: $PY -m unittest studio.web.tests.test_server -v
```

`make_fixtures.py` 生成 14 篇演示论文：已完成的论文用真实的 `scorer.score()` 与 `orchestrator.build_summary()` 生成；
进行中的论文和边界情况（prep 失败、层内编排器异常、重置后残留旧 summary、占位 summary，键名以 `demo_` 开头）按真实文件的形状直接写出。
IES134 结果也按真实形状生成（分能流的迭代次数、大量为 null 的 `max_err`、额外方法键、`original_base` 原样运行工况）。
所有结果均为合成数据（meta 中 `demo: true`）。有 matplotlib 的 Python 会画出正式图片，否则用内置的极简 PNG 绘制器。

### 统计口径 / Counting

- **复现成功率** = 复现成功 / (复现成功 + 部分复现 + 未复现)。已跳过、进行中、排队中不计入分母。
- **流程出错**（`prep_failed` / `prep_error` / 编排器 `error`）单独计数，不算“未复现”；若出错前已有复现或部分复现的轮次，则按该轮结论计。
- 复现已结束、只剩 IES134 对比在跑的论文按复现结论计数。
- dry 模式上传的论文在论文库中显示“dry 演练”，不计入任何 KPI。

## 页面 / Pages

| 路由 | 内容 |
|---|---|
| `#/` 工作台 | 类 Claude/Codex 的输入框：拖放论文 PDF/Markdown/TeX/Word 与数据、代码、压缩包，提示词、模型选择、复现模式、「PDF 解析」（服务器 MinerU 或自己的 MinerU API Key）、建议提示词；KPI 条；最近任务与动态 |
| `#/dashboard` 总览 | KPI、结论环形图、复现阶梯分层、引用数 × 得分散点图（对数轴）、IES134 结论、动态流 |
| `#/papers` 论文库 | 搜索 + 结论/类别/能流/层级/年份筛选；卡片含得分环、流水线圆点（P·A1·A2·B1·B2·C1·C2·I） |
| `#/paper/<key>` 论文详情 | 结论卡、方法与可行性、轮次时间线与事件、数值目标表、主张核验、结果图（灯箱）、IES134（**修改后的 IES134 会醒目标注修改内容与原因**）、报告、审计 |
| `#/compare` 横向比较 | 可排序矩阵 + 按能流分组的 IES134 榜单 |
| `#/jobs/<id>` 任务 | 9 步流水线、对话式过程记录、所用 PDF 解析方式（云端 API + 掩码密钥 / 服务器 MinerU）、失败原因与“从此步重试”（解析失败时可重新填入 MinerU API Key），每 3 秒刷新 |
| `#/method` 方法与规则 | 流程图、固定轮数、通过判据、主张核验、IES134 适配政策、防作弊、实时通过率 |

## v2 网站 / v2 site (`/v2/`)

2026-11-17 会议后的改进版，与 v1 并存（v1 的 `static/app.css`、`static/app.js` 不变，`static/index.html` 只在导航栏加了指向 `/v2/` 的“新版”链接）。前端在 `static/v2/`（`index.html`、`app.css`、`app.js`、`data/ies134_topo.json`），数据来自 `/api/v2/*`（`v2data.py`）。

| 路由 | 内容 |
|---|---|
| 布局（2026-11-28） | 左侧可收起的导航栏（勾选「常驻侧边栏」或 ⌘/Ctrl + \ 切换；窄屏自动改为抽屉）：工作台 / 总览 / 论文库 / 算法库 / 工程模型库 / MCP 接入 / 评测规则 |
| `/v2/#/` 工作台 | 工程问题求解 / 学术论文复现两个入口；输入框下方「模型 · 推理强度 · PDF 解析 · 检索范围」均带标签；每个入口 4 个快捷提问（等宽四列）；工程案例与学术案例 |
| `/v2/#/algorithms` 算法库 | 复现与迁移中调用的开源库（pandapower、SciPy、NetworkX、Numba、CVXPY、HiGHS 等，标注在已复现论文代码中调用的论文数）及推荐库，附 pip / conda 安装、验证命令与下载链接 |
| `/v2/#/dashboard` 总览 | 展示集 KPI、各类别堆叠条（合计 = 纳入统计总数）、复现阶梯、WoS 引用 × 得分散点（对数轴，注明截至日期）、IES134 与牛顿–拉夫逊法比较 |
| `/v2/#/papers` 论文库 | 两级分类标签、结论 / 能流（电 / 气 / 冷热）/ 年份 / 搜索；默认“代表性论文”（每小类前 10），可切到“全部论文”（每页 10 篇） |
| `/v2/#/paper/<key>` 论文页 | 中间按 ① 原论文信息 → ② 补充与修改条件 → ③ 生成的代码 → ④ 原算例核验（结论卡、原图对照、数值、结论）→ ⑤ 工程迁移 → ⑥ 过程与校核记录；右侧结果栏（核验通过条数、首次通过层级、迁移状态、下载、本页目录） |
| `/v2/#/compare` 横向比较 | 只含展示集，表格与电 / 气 / 冷热三组榜单均每页 10 条 |
| `/v2/#/method` 方法与规则 | 流程图、评分规则、分类定义、统计口径、潮流计算统一设置、WoS 数据来源、IES134 网络查看器 |
| `/v2/#/jobs`、`/v2/#/jobs/<id>` | 上传任务（同 v1） |

展示集 = 已尝试复现（复现成功 / 部分复现 / 未复现）、不属于优化调度类、且不是重复记录的论文（`show`，重复记录带 `dup_of`）；分类尚未生成时按 v1 类别回退。IES134 结果只对复现成功或部分复现的论文展示和计数；相对牛顿法速度只在两种方法都收敛时给出。重复记录和优化调度类论文的直接链接只显示一条说明。所有界面文字集中在 `static/v2/app.js` 顶部的 `UI` 对象中，便于统一润色。

## API

`GET /api/health · /api/config · /api/overview · /api/papers · /api/papers/<key> · /api/compare · /api/jobs · /api/jobs/<id>`
`POST /api/jobs`（multipart：`files`（可多个）/`file`、`main`、`prompt`、`model`、`rounds`、可选 `mineru_key`；或原始请求体 + `X-Filename` / `X-Prompt` / `X-Model` / `X-Rounds`，值做 URL 编码）
`POST /api/jobs/<id>/retry`（从失败的那一步重跑；可选 JSON 请求体 `{"mineru_key": "..."}` 换一个新密钥）· `GET /files/<key>/<relpath>`（白名单，见下）。
`GET /api/history`（侧边栏历史对话：本访客的求解与复现任务，按最近活动排序）· `POST /api/history/hide`（JSON `{"kind": "solve"|"job", "id": "..."}`，只对本访客隐藏，不删除任务）。
`POST /api/solve/<id>/stop` · `POST /api/jobs/<id>/stop`：停止运行中的任务（结束整个进程树，状态记为 `stopped`，已完成的步骤保留；之后可用对应的 `retry` 从停止处继续）。
访客身份：首次提交时下发 HttpOnly Cookie `p2e_vid`，任务的 `job.json` 只存其哈希 `owner`。`/api/solve`、`/api/jobs`、`/api/history` 只列出本访客的任务；停止、重试、追问、上传、打包只允许提交者本人（服务器本机直连不受限，并能看到没有 `owner` 的旧任务）。公开快照里 `/api/history` 为 `{"items": [], "readonly": true}`，历史区不显示。
所有错误均返回 JSON（`{"error": "..."}`），不向客户端输出 traceback；API 响应 `Cache-Control: no-cache, no-store`。

## 配置 / Config (`studio/web/config.json`)

见 `config.example.json`。没有 config.json 时为安全的 **dry** 模式（只记录步骤，不连服务器）。

- `compute.mode`：`ssh`（rsync 到 `compute.host:compute.root/papers/up_<id>/src`，nohup 启动 `orchestrator.py run-one` 并记录远端 PID）、`local`（在本机运行编排器；Linux / macOS / Windows 均可，Windows 的文件锁与进程树经 `studio/compat.py` 适配）、`dry`、`demo`（模拟进度，界面标注“演示模式”）。
- 跟踪步骤每 4 次轮询检查一次编排器是否存活（ssh：`kill -0 PID`；本机：进程句柄），status 进入 `error` / `prep_failed` 或进程退出时立即失败并给出 runner.log 最后一行，可“从派发重试”。
- MinerU 重试会先复用服务器上已完成的解析结果；否则解析到新的输出目录。
- `compute.launch`：`run-one`（默认；同步时不带 `READY`，避免正在 `run --watch` 的批处理重复接手）或 `watch`（只同步，交给 watch 批处理）。
- `mineru.mode`：`ssh`（scp 到 `gpu-host` 运行 `run_mineru.sh <pdf> <outdir> standard` 再取回 markdown 与 images）、`local`（`mineru.command`，含 `{pdf}` `{outdir}`）、`api`（MinerU 云端 API，mineru.net v4，`studio/web/mineru_api.py`；模型 `mineru.api_model`，默认 `vlm`）、`skip_if_md`、`dry`。上传 `.md` 时总是跳过解析；论文 PDF 与补充 PDF 走同一套解析。
- **用户自己的 MinerU API Key**：工作台「PDF 解析」选「我的 MinerU API Key」后，密钥随上传以 multipart 字段 `mineru_key` 发送。带密钥的任务**无论 `mineru.mode` 是什么**都用云端 API 解析；云端失败时，若 `mineru.mode` 是 `ssh` / `local` 就改用该服务器 MinerU（过程记录里有说明），否则该步失败并给出提示。一次失败后，同一任务的其余 PDF 直接走服务器 MinerU。`mineru.mode = api` 而任务没有用户密钥时，使用服务器进程环境变量 `MINERU_API_KEY`（运营方密钥），两者都没有则解析失败。compute 为 `dry` / `demo` 时从不调用任何解析服务（也不消耗用户额度）。
- **密钥处理**：密钥只放在服务器内存（按任务编号），通过环境变量 `AI4R_MINERU_KEY` 传给该任务的 jobrunner 子进程；jobrunner 启动时立即把 `AI4R_MINERU_KEY` 与 `MINERU_API_KEY` 从环境中移除，编排器、ssh、本地 MinerU 命令都拿不到。密钥**从不写入磁盘**（job.json、runner.log、uploads 目录、论文目录都没有），任何接口都不回显；日志与错误信息里出现的密钥会被替换成掩码。job.json 只记录 `mineru_request`（`api` / `server`）、`mineru_key_hint`（如 `sk-…zCkL`，只留末 4 位）和解析后的 `mineru_via`（`api` / `server`）。服务器进程存活期间“从此步重试”会复用内存里的密钥；服务器重启后密钥丢失，重试请求可带新密钥，否则按配置的方式解析并在过程记录中写明。浏览器端只有勾选「在本浏览器记住」时才把密钥存进 localStorage（默认不存）。
- **平台不提供模型额度（2026-11-27 会议）**：访客必须填写自己的模型 API Key。`platform_keys` 中配置的课题组密钥只在服务器本机直连（`is_internal`）时可用；如需恢复对外试用，设 `platform_keys_scope: "public"`。方法检索任务触发的复现沿用该任务的模型与访客密钥（只在服务器内存中）。
- **访客任务不进公共统计**：上传任务（`meta.user_upload`）只有被 `curation_v2/classes_v2.json` 或 `excluded.json` 收录后才参与总览、论文库、横向比较与精选；未收录的访客任务在 `/api/v2/papers` 中带 `visitor: true`、`show: false`。
- **测试根目录**：`compute.sealed`（计算服务器上的绝对路径）让该站点的复现使用独立的封存目录，并作为 `AI4R_SEALED_ROOT` 传给编排器（编码智能体的读取禁止规则随之指向该目录）。真实密钥联调用独立的本地根目录 + `compute.root`/`compute.sealed`/`solve.root` 指向计算服务器上的独立目录，见项目 Readme §20。
- 方法检索任务页提供“下载本任务结果”（`/api/solve/<id>/result.zip`：只含 out/ 下的答案、排名、问题卡、候选与追问的图和代码，不含日志、输入与密钥）。
- **模型目录（2026-11-28）**：`models.catalog: true` 时 `models.available` 取自 `models_catalog.json`：按厂商分组（国内：Kimi、DeepSeek、通义千问、智谱 GLM；国外：OpenAI · Codex、Anthropic · Claude；自定义通用；本地部署），每个厂商列出多个模型及其 API 名称。原有模型编号（`kimi`、`deepseek`、`qwen`、`claude-*`、`gpt-6.1-sol`）保留，旧任务照常解析；config 中同编号条目只能覆盖 `base_url`、`api_model`、`configured`。`/api/config` 额外返回 `vendors`、`internal` 与 `server_parse`。
- **OpenAI API Key（provider `openai`）**：由 Codex CLI 调用，访客的密钥放在每次调用临时建立的 `CODEX_HOME` 中（只复制服务器的 `config.toml`，从不复制登录信息 `auth.json`），通过 `CODEX_API_KEY` 传入，调用结束后删除临时目录并从日志中抹去密钥。编排器以 `AI4R_AGENT=codex_api` 运行；网页派发前先检查计算服务器上的 orchestrator.py 是否支持该模式，不支持即失败（旧版本会忽略该模式而改用服务器自己的 Codex 登录，2026-11-28 联调发现）。密钥被拒（401 / invalid_api_key / 额度不足）时立即失败，不再按网络中断等待重试。`provider: codex`（Codex CLI 使用本机登录）只在本机直连或本地部署时可选，网页访客得到 403。
- **PDF 解析只用访客自己的 MinerU Key**：访客上传以 PDF 为正文的论文时必须填写 MinerU API Key（或改传 Markdown / LaTeX / Word），否则 400；任务记录 `server_parse: false`，云端解析失败时也不会改用课题组服务器。需要恢复对外的服务器解析时设 `mineru.server_scope: "public"`。
- **论文页代码查看**：`GET /api/v2/papers/<key>/code` 列出该论文下载资料包中智能体编写的代码（复现与迁移的 `code/`，不含随包的 IES134 计算核心），`/code/<path>` 返回单个文件（≤ 400 kB）。快照导出时一并导出，魔搭静态站点同样可看。
- **访客自己的复现结果**：任务完成后任务页「生成下载资料」→ `POST /api/jobs/<id>/package` 在计算服务器上按该站点的 `compute.root` / `compute.sealed` 打包（`jobpkg.py` 复用 `tools/build_packages.py` 的打包与本地复核），zip 存在 `uploads/<id>/package/`，只能通过该任务编号下载（`GET /api/jobs/<id>/package.zip`），不进入公共资料包目录。
- `models.available`：工作台的模型列表；只有 `provider: codex` 的模型会作为 `AI4R_MODEL` 传给编排器，其他模型在 `configured: true` 之前显示“需配置 API”，服务器也会拒绝。

## 同步 / How sync works

`sync.py` 用 rsync 从计算服务器把**安全文件**镜像到本地批处理根目录，并写 `sync_state.json`（页脚显示“最近同步”）：

```
papers/*/status.json, papers/*/summary.json, papers/*/src/meta.json（只有书目信息）
papers/*/rounds/*/{figures/**, score.json, REPORT.md, ASSUMPTIONS.md}
papers/*/ies134/{figures/**, *.md, ies134_results.json}
papers/*/notes/{*.md, *.png}
manifest.json
```

rsync 带 `--no-links --max-size=25m`：符号链接不复制，单个文件不超过 25 MB。缺少 rsync/ssh 时写入失败状态而不是崩溃，`--loop` 会在下一轮继续。
Windows（2026-12-03 在 Windows 11 上按「本地部署」页完成部署、测试与 MCP 接入，记录见 `docs/windows_deploy_test_20261203.md`）：本机模式下文件锁、进程树与目录链接经 `studio/compat.py` 适配；网页服务启动时以 UTF-8 模式（`-X utf8`）重新运行自身，所起的任务进程随之使用 UTF-8；npm 安装的 codex / claude 命令绕过 `.cmd` 包装直接启动（cmd.exe 会把多行提示词截断在第一行）；`bash -lc`（智能体命令行、mineru.mode=local）使用 Git for Windows 自带的 Git Bash；compute.mode=ssh 需要 OpenSSH 与 rsync（可用 WSL 2）。

上传任务的 `track` 步骤对单篇论文使用同一套规则（`common.PAPER_INCLUDES`）。`sync.py --print-cmd` 可查看完整命令，`--dry-run` 只预览。

## 隐私与版权 / Privacy rules

- 论文正文（`src/paper.md`）、盲稿（`work/`、`ies134/paper/`）、IES134 kit、Agent 日志与提示词、封存目录（`*-sealed`）**从不同步到本地网页、从不被服务**。
- `/files` 只服务 `rounds/*/figures/**`、`ies134/figures/**`、`rounds/*/{REPORT,ASSUMPTIONS}.md`、`ies134/*.md`，扩展名限 png/jpg/svg/csv/json/md；路径先 resolve 再校验前缀，`..`、编码绕过、绝对路径均返回 404。
- `/api/papers/<key>` 只带 `src/meta.json`（书目信息），不含正文。
- 批处理根目录（含上传的 PDF）在 git 之外，只在项目服务器之间传输。
- `/files` 的响应带 `Content-Security-Policy: sandbox`，md/csv/json 以 `text/plain` 返回；任何路径段是符号链接都返回 404。
- POST 接口检查 `Host`（只接受 127.0.0.1 / localhost / [::1] 或 `--host` 指定的地址）与 `Origin`（必须与 Host 一致），防止其他网页跨站发起任务或 DNS rebinding；`--host 0.0.0.0` 时只检查 Origin。
- 默认只监听 `127.0.0.1`；对外展示时请放在受控网络或反向代理之后（服务器没有登录认证）。

## 文件 / Files

```
studio/web/server.py          HTTP server + JSON API (ThreadingHTTPServer)
studio/web/jobrunner.py       upload pipeline: parse → stage → dispatch → track (job.json)
studio/web/sync.py            rsync mirror of safe result files
studio/web/common.py          config defaults, rsync include rules, helpers
studio/web/config.example.json
studio/web/static/            index.html, app.css, app.js, assets/logo.svg
studio/web/fixtures/make_fixtures.py
studio/web/mineru_api.py      MinerU cloud API client (mineru.net v4 batch upload; key per call, never stored)
studio/web/uploads.py         multi-file uploads: paper + data / code / archives -> supplied/ + MANIFEST.json
studio/web/tests/test_server.py, test_mineru_key.py, test_batch_supplied.py
```
