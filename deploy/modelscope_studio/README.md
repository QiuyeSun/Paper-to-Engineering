# Paper-to-Engineering 公开只读快照 · 魔搭创空间部署

把本机正在运行的 Paper-to-Engineering 网站（`studio/web/server.py`，http://127.0.0.1:8780/）导出成一份只读快照，放到魔搭创空间（modelscope.cn/studios，国内站，免费 CPU）上，组内电脑和手机打开链接即可浏览。快照里只有网页展示需要的数据，没有任务提交、上传、追问和计算功能。

本目录只放部署程序和说明，不含数据。数据包由导出脚本生成在 `../../../dist/modelscope_studio_snapshot/`（不进 git）。

## 文件

| 文件 | 作用 |
|---|---|
| `app.py` | 只读服务器，只用 Python 标准库。默认监听 `0.0.0.0:7860`，读取同目录的 `snapshot.zip`（不解压）。GET 按清单返回页面、`/api/...` 数据和图片；POST/PUT/PATCH/DELETE 一律返回 403 `{"error":"只读演示版，不支持提交"}`。 |
| `notice.html` | 由 `app.py` 在返回 `/v2/` 时插到页面顶部的一行提示：“公开只读演示版，数据快照导出于某日，上传、提交与追问已关闭”。`app.js` 和 `index.html` 本身不改。 |
| `requirements.txt` | 没有依赖，只有注释。 |
| `ms_deploy.json` | 创空间部署配置：Gradio 6.29.1、免费 CPU（`platform/2v-cpu-8g-mem`，按需分配）、镜像 `ubuntu22.04-py311-torch2.9.1-modelscope1.35.0`。取值来自平台接口 `/api/v1/studios/free_instance`、`/images`、`/sdk-version/gradio`（2026-11-24）。 |
| `redeploy.sh` | 更新线上空间的一键脚本：导出 → 拷入空间本地仓库 → 逐文件核对哈希并本机冒烟测试 → 提交 → 推送。见第七节。 |
| `SPACE_README.md` | 空间卡片用的公开说明，导出时复制为 `upload_gradio/README.md`。本文件含本机路径，不上传。 |
| `../../studio/web/tools/export_snapshot.py` | 导出脚本。 |

## 一、导出快照（每次网站改动后重做）

前提：本机网站在 8780 端口运行。导出只发 GET 请求，不写网站目录，约 10 秒。

```bash
cd <REPO>
python3 studio/web/tools/export_snapshot.py --static-site
```

输出在 `<WORKSPACE>/dist/modelscope_studio_snapshot/`：

- `upload_gradio/`：Gradio 路线要上传的全部文件（`app.py`、`notice.html`、`requirements.txt`、`ms_deploy.json`、`README.md`（即 `SPACE_README.md`）、`snapshot.zip`）。
- `upload_static/`：静态路线的文件树（加 `--static-site` 才生成）。
- `snapshot/`：解开的快照和 `manifest.json`（每条路径对应文件、类型、SHA-256、字节数）。
- `export_report.json`：数量、大小、缺失文件、被拒文件、隐私扫描结果。

导出时直接复制 `studio/web/static/` 下的 `index.html`、`assets/`、`v2/` 全部文件，所以前端改了导航或新增页面后，重新导出即可带上。`app.js` 里新出现的固定 `api("/api/...")` 接口会自动抓取；带参数的新接口用 `--extra-api /api/xxx` 补上。

隐私扫描不通过时脚本报错退出，不生成上传包，原因写在 `export_report.json` 的 `privacy_problems`。

可选：`--png-opt` 用 zopflipng 对 200 kB 以上的 PNG 做无损重压缩，约省 10%，但 2000 张图要一小时左右，默认不开。

### 下载资料包（下载复现资料 / 下载案例资料）

论文页右上角的“下载复现资料”和案例页的“下载案例资料”按钮，指向预先打好的 zip。导出脚本从资料包目录 `batch_runs/packages/` 取包，这个目录由打包工具生成，不进 git：

- 论文包放在 `papers/<KEY>.zip` 和 `papers/<KEY>.json`，KEY 含变体，如 `JTZTDV3I_kimi`。快照路由为 `/files/<KEY>/package.zip`，下载文件名 `P2E_<KEY>_repro.zip`。
- 案例包放在 `cases/<CASE_ID>.zip` 和 `cases/<CASE_ID>.json`。快照路由为 `/files/_cases/<CASE_ID>/package.zip`，下载文件名 `P2E_<CASE_ID>_case.zip`。

收录规则：

- **收录范围**：只收已导出的论文（显示集、首页案例、动态栏、案例回答提到的论文及其国产模型变体）和 12 个工程案例。
- **服务器已拒绝的不收**：服务器接口里 `package` 为 `null` 的不收。重复项（`dup_of`）和 dispatch 类条目也不收。
- **按钮与快照一致**：导出的论文 JSON 和案例 JSON 里的 `package` 字段，按快照实际收录的包重写（`url`、`bytes`、`sha256`、`built`、`ies134_data`）。没收的写成 `null`，页面就不显示按钮。
- **逐项打开检查**：每个 zip 都在内存里打开，逐个文件检查。
  - 文本文件用与网页相同的规则扫描：绝对路径、计算服务器名（含 `compute-host`）、内网 IP、形似密钥的字符串、`studio/web/config.json` 中的密钥值。另外加查较短的 `sk-` 密钥，以及 `api_key`、`token`、`password` 等字段被写成字面量的情况（占位符和 `os.environ` 读取不算）。
  - 二进制文件只查绝对路径和密钥。
  - 文件名按打包规则的排除表检查：PDF、jsonl、log、prompt.md、brief.md、last_message.txt、FEEDBACK.md、sealed、prep、targets、logs、uploads、fulltext、orig、runs、outputs、previous、各类缓存目录、config.json、.env 和私钥文件。不安全的文件名（绝对路径、`..`）和符号链接也算命中。
  - 任何一项命中，导出中止，`export_report.json` 的 `privacy_problems` 记为 `路由!包内路径`。
- **跳过而不中止的情况**：下面这些包不收，记入 `export_report.json → packages.left_out`，导出照常完成：
  - 大于 `--max-package-mb`（默认 30）；
  - 含 IES134 数据（`case_ies134*.json`、`ies134/kit/conditions|reference/`，或元数据 `ies134_data=true`）的包默认收录（用户 2026-11-27 同意随包分发），但 NOTICE 必须带 IES134 出处（DOI 10.7500/AEPS20250627005），否则不收；加 `--no-ies134-data` 时这类包一律不收；严格扫描照常逐个条目进行；
  - zip 损坏；
  - 根目录不是 `<KEY>_repro/` 或 `<CASE_ID>_case/`；
  - 缺 README.md、MANIFEST.sha256、LICENSE 或 NOTICE；
  - MANIFEST.sha256 与实际文件不符；
  - 包内还有压缩包；
  - zip 与 `.json` 或接口里的 sha256 不一致（多半是包重建后元数据没更新）。
- **本地目录没有包时**：本地包目录里没有、但服务器接口给出标准路由的包，会改从服务器 GET。
- **导出报告**：`export_report.json` 的 `packages.items` 列出收录的包，`by_kind.packages` 给出总大小。包在快照 zip 里不再压缩。

相关选项：

- `--package-store DIR` 换资料包目录，也可以设环境变量 `AI4R_PACKAGE_STORE`；
- `--max-package-mb N` 设单包上限；
- `--no-packages` 不收任何包，按钮全部隐藏；
- `--no-ies134-data` 不收录含 IES134 数据的包（默认收录；旧参数 `--allow-ies134-data` 仍可接受，已无作用）。`redeploy.sh --no-ies134-data` 会把该参数传给导出。

`app.py` 对 `.zip` 路由加 `Content-Disposition: attachment; filename="P2E_…zip"`（文件名取清单里的 `download` 字段，没有则从路由推出），`Content-Type: application/zip`，在魔搭的 iframe 里也会直接下载。Gradio 前门转发 `/files/` 时原样带上这个头。静态路线（nginx）不能加这个头，靠页面链接上的 `download` 属性下载。

测试：`python3 -m unittest studio.web.tests.test_snapshot_packages -v`。测试用合成的资料包目录和一个假的网站接口，检查收录、跳过、隐私命中导致中止、`app.py` 的下载头。

## 二、本地预览

```bash
cd <WORKSPACE>/dist/modelscope_studio_snapshot/upload_gradio
python3 app.py --port 7861 --host 127.0.0.1 --verify
# 浏览器打开 http://127.0.0.1:7861/v2/
```

`--verify` 启动前逐个核对 SHA-256。终端里出现 `[miss] /路径` 说明页面请求了快照里没有的内容。

## 三、上传到魔搭创空间（账号持有人操作）

### 路线 A：Gradio 类型（推荐，不需要阿里云实名）

1. 登录 https://modelscope.cn/studios ，点“创建创空间”。
2. 名称可用 `ai4r-studio-demo`。可见性先选**非公开**，自己验收后再改公开。
3. SDK/应用类型选 **Gradio**；资源选标为免费的 **免费CPU，按需分配（2 vCPU / 8 GB）**；Python 镜像选 3.10 或 3.11 均可。
4. 把 `upload_gradio/` 里的 6 个文件上传到空间根目录（不要带外层文件夹）。`snapshot.zip` 约 185 MB：
   - 网页上传如果拒收大文件，改用 git：在空间页面复制仓库地址，`git lfs install` → `git clone <仓库地址>` → 把 6 个文件拷进去 → `git lfs track "*.zip"` → `git add -A && git commit -m "snapshot" && git push`。推送需要账号的访问令牌，由账号持有人输入。
5. 平台按 Gradio 方式执行 `python app.py`，`app.py` 自己监听 7860 端口，不需要另填启动命令。如果控制台要求填写，填 `python app.py`。
6. 启动后检查：首页、总览、论文库、任一论文页、横向比较、评测规则、平台框架、任一工程案例回放能打开，图片正常；点“发送”应提示“只读演示版，不支持提交”。
7. 需要组外人看时再改为公开，把空间链接发出去。

`app.py` 没有用到 gradio 库，只是借用 Gradio 类型“直接运行 app.py、对外开放 7860”的运行方式。如果平台日志显示它在找 gradio 界面而不转发 7860，改用路线 B 或 C。

### 路线 B：Static 类型（不需要 Python，用 nginx 直接发文件）

魔搭的 `deploy_schema.json` 列有 `static` 类型：根目录要有 `index.html`，平台用 nginx 原样提供文件，不做构建。

- 上传 `upload_static/` 下的全部内容（约 2500 个文件、210 MB，含其中的 `ms_deploy.json`），文件多，只能用上面的 git 方法推送。
- 静态版的 `v2/index.html` 在导出时加了一小段脚本：把 `/api/xxx` 请求改读 `/api/xxx.json`，把写操作就地返回 403，并加同样的顶部提示。用本机 `python3 -m http.server` 测过，nginx 下的行为未实测。
- `upload_static/api/config.json` 是网站对外公开的模型列表（已去掉主机名），不是 `studio/web/config.json`。

### 路线 C：Docker 类型（需要账号先绑定阿里云并实名）

在 `upload_gradio/` 里加一个 `Dockerfile`：

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY app.py notice.html snapshot.zip ./
EXPOSE 7860
CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "7860"]
```

创建空间时类型选 Docker，端口 7860，资源选免费 CPU。实名绑定只能由账号持有人完成。

## 四、当前快照（2026-11-24 导出）

| 项 | 数量 | 大小 |
|---|---|---|
| 静态页面文件（index.html、app.js、app.css、v2/data 等） | 8 | 0.9 MB |
| 接口数据（JSON） | 389 | 32.8 MB |
| 论文图（原文图、复现图、IES134 图、报告 md） | 2001 | 171.8 MB |
| 工程案例文件（回答 md、结果图、题录） | 99 | 3.6 MB |
| 合计 | 2497 条路径 | 解开 209 MB，`snapshot.zip` 185 MB |

- 论文详情 356 篇：显示集 200 篇（与网站 `inDisplay` 相同），加首页案例卡、动态栏、12 个工程案例回答里提到的论文和它们的重复项指向。
- 工程案例 12 个及其背后 12 个求解任务；任务列表（`/api/solve`）只保留这 12 个，访客任务不导出。
- 导出时服务器上缺失的引用文件：0。本地 `app.py` 和静态两种方式，用无头 Chrome 渲染 27 个页面（首页、总览、论文库、7 篇论文页、横向比较、评测规则、平台框架、任务页、1 个求解页、12 个案例完整回放），页面里引用的 208 个资源全部 200，服务器无 404。

## 五、隐私检查清单

导出脚本自动做下面这些，`export_report.json` 记录结果：

- [x] 只抓服务器已对外公开的路由，`/files/` 只取服务器白名单内的图和报告（`rounds/*/figures`、`ies134/figures`、`ies134/*.md`、`orig/*.png|jpg`），不含论文 PDF 和全文。
- [x] 不导出 `/api/jobs`（导出为空列表）、上传文件、日志、codex jsonl、`config.json`、sealed/prep/targets 目录。
- [x] 求解任务文件不取 `search_evidence/`、`paper_search/`、`search_cache/`、`fulltext/`、`input/`、`work/`、`library/`、`kit/` 下的内容（其中有网页抓取和论文全文）。
- [x] `/api/config` 去掉计算服务器和 MinerU 主机名、接口地址；`/api/overview` 去掉同步主机名。
- [x] 文本中的本机和服务器绝对路径（`/Users/<用户名>/`、`/home/<用户名>/`）替换为 `~`，计算服务器名替换为“计算服务器”，内网 IP 替换为 `x.x.x.x`；网页检索留下的带签名下载链接（如 `X-Amz-Credential`）去掉查询参数。
- [x] 扫描全部文本：残留绝对路径、主机名、内网 IP、形似密钥的字符串，以及 `studio/web/config.json` 中任何密钥值（只在内存中比对，不打印、不写出）。任何一项命中即中止。
- [ ] 人工：上传前打开 `upload_gradio/` 看一眼文件列表，只应有上表 6 个文件。
- [ ] 人工：公开空间的文件区任何人都能下载 `snapshot.zip`，内容与网页上能看到的一致；不要把研究仓库、`batch_runs`、`studio/web/config.json` 放进空间。
- [ ] 人工：盲审版论文里引用的地址要另做不含课题组标识的入口（页脚等由主站决定）。

## 六、已知限制

- 免费实例闲置一段时间会休眠，再访问时要等几十秒唤醒。
- 只读：上传论文、提交工程问题、追问、重试、复现都不可用，点了会提示“只读演示版，不支持提交”。首页输入框仍显示，页面顶部有提示。
- 数据停在导出那一刻；网站更新后要重新导出、重新上传 `snapshot.zip`。
- 案例回放里指向内部复现任务（`#/jobs/...`）的链接会显示“未找到该任务”，因为任务记录不导出。
- 只收录 356 篇论文的详情；从别处手工输入其他论文编号会显示“未找到该论文”。
- 创空间页面把应用放在 iframe 里，独立域名根路径提供服务；如果平台改为子路径代理，`/api/...` 这类绝对路径会失效，需要改用路线 C。
- 免费 CPU 2 核，`app.py` 用线程处理并发，组内几十人同时浏览没有问题，未做压力测试。

## 七、现行线上部署与更新流程

### 现状（2026-11-25）

| 项 | 值 |
|---|---|
| 空间 | 魔搭 `IES134/IES134`（2026-11-24 覆盖原 Streamlit 测试版） |
| 地址 | 空间页 https://www.modelscope.cn/studios/IES134/IES134 ；独立域名 https://ies134-ies134.ms.show/v2/ |
| 部署设置 | Gradio 6.29.1；免费 CPU，按需分配（2 vCPU / 8 GB，北京区）；镜像 ubuntu22.04-(cuda12.8.1)-py311-torch2.9.1-modelscope1.35.0；无环境变量 |
| 空间本地仓库 | `../../../dist/ms_space_IES134`（不进本仓库）。git 用户名 `oauth2`，访问令牌在 macOS 钥匙串；只对该仓库启用 git-lfs（`git lfs install --local`），`*.zip` 走 LFS |
| 可见性 | 2026-11-25 起为“仅公开体验”（接口字段 ProtectedMode=1）：任何人不登录即可打开空间页使用网站，空间文件不公开（匿名请求文件列表返回 404，snapshot.zip 不能被下载）。独立域名 ies134-ies134.ms.show 不经空间页直接访问返回 403，分享一律用空间页链接 |
| 平台行为 | 构建在香港构建机上做，约 10 分钟，其中大部分是把含 snapshot.zip 的镜像层推到镜像仓库；闲置会休眠，唤醒后第一次加载约 10 秒 |

### 更新一个新版本

1. 本机网站（8780 端口）先改好，`node --check studio/web/static/v2/app.js`。
2. 运行脚本（在本仓库根目录）：

   ```bash
   deploy/modelscope_studio/redeploy.sh -m "说明这次改了什么"
   ```

   脚本依次做：导出快照并检查 `export_report.json`（隐私问题或缺失文件非零即停）→ `git pull` 空间仓库 → 拷入 6 个文件 → 在空闲端口启动 `app.py --verify`（逐文件核对 SHA-256）→ 检查 `/`、`/v2/`、`/v2/app.js`、`/api/overview`、`/api/compare` 为 200、POST 为 403、快照里的 app.js 含深链修复 → 提交并推送。任一项失败都不会提交。已导出过可加 `--no-export`。
3. 打开空间页“空间管理 → 重新部署”，弹窗里核对“文件变化”（通常只有 snapshot.zip）和“部署设置 0 处变更”，点“确认部署”。页面实际调用的是 `PUT /api/v1/studio/IES134/IES134/reset_restart`，状态依次为 CreatingBuildingImage → Creating → Running（可在“查看日志 → 构建日志”看进度，日志面板默认不自动刷新，要点“马上刷新”）。
4. Running 后检查：工作台、总览、论文库、任一论文页（结果图、IES134 拓扑图）、横向比较、评测规则、平台框架、任一案例回放；再打开一个深链（见下）确认直接落到论文页。
5. 访问令牌如果重新生成过，第一次推送会在终端提示输入：用户名 `oauth2`，密码填新令牌，钥匙串会更新。

### 深链（单篇论文页链接）

- 分享格式：`https://www.modelscope.cn/studios/IES134/IES134?app_path=%2Fv2%2F%23%2Fpaper%2F<论文编号>`；其他页面把 `paper/<编号>` 换成 `framework`、`method`、`compare`、`papers`、`case/<编号>`。独立域名不经空间页访问会返回 403，不要用它分享。
- 2026-11-25 修复过程：
  1. 现象：分享 `…?app_path=/v2/#/paper/U8DUWPIV` 打开后显示“页面不存在”，站内点击跳转正常。
  2. 定位：读取空间页里应用 iframe 的地址，平台把查询串接在 # 后面，实际加载的是 `/v2/#/paper/U8DUWPIV?t=…&__theme=light&studio_token=…&backend_url=/`。路由正则 `^#\/paper\/([^/]+)$` 因为查询串里有 `/` 而不匹配，其余路由（`#/framework?…` 等）同样不匹配。
  3. 修复：`studio/web/static/v2/app.js` 路由前加 `cleanHash()`，去掉 # 后第一个 `?` 起的全部内容（现有路由都不在 hash 里用查询串），并用 `history.replaceState` 把地址栏里的 hash 换成干净的（不触发 hashchange，studio_token 也不留在地址里）。提交 2ad895c。
  4. 验证：本机 8780 上依次打开带查询串的 `#/paper/U8DUWPIV?…`、`#/framework?…`、`#/?…`、`#?…`、`#/papers?…`，均落到正确页面、导航高亮正确、地址被清理，控制台无错误；再重新导出快照，用 `redeploy.sh --no-export` 冒烟测试并推送（空间提交 9caef37），线上重新部署（约 8 分钟）后，用全新无登录的无头 Chrome 打开 `…?app_path=%2Fv2%2F%23%2Fpaper%2FU8DUWPIV`，直接显示该论文页（复现结论 100%、12/12），深链修复生效。

### 根地址“Could not load this space”（2026-11-25 修复）

1. 现象：深链能打开，但直接打开空间页 https://www.modelscope.cn/studios/IES134/IES134 显示“错误 / Could not load this space”。
2. 定位：用无登录的独立浏览器上下文看网络请求。Gradio 类型空间在 `/` 不显示应用自己的页面，而是加载平台自带的 Gradio 前端（`g.alicdn.com/sail-web/modelscope-gradio/0.6291.0`），再向应用要 `/config`；原来的标准库服务器没有这个接口，网关返回 500 `get config failed`，前端就报错。带 `app_path` 的深链直接加载 `/v2/`，绕过了这一步，所以能用。
3. 修复：`app.py` 在装有 gradio 的环境里（平台镜像自带 gradio 6.29.1 / fastapi / uvicorn）改为“Gradio 前门”模式：`/` 是一个最小 Gradio 页面，页面脚本（`mount_gradio_app(js=...)`）把访客转到 `/v2/`（保留 # 路由），并显示“如未自动跳转请点击这里”；`/v2`、`/api`、`/files`、`/healthz` 和快照自带的 `/assets/logo.svg` 转给原来的只读服务器（在本机回环端口运行，代码不变），其余 `/assets/` 留给 Gradio 自己。本机没有 gradio 时仍是原来的纯标准库模式；`--front plain|gradio|auto` 可强制。提交 dca8ce6，空间提交 35e1d81。
4. 验证：本机 gradio 6.29.1 下 `/config`、`/v2/`、接口、图片、`/assets/logo.svg` 均 200，POST 403，浏览器打开 `/` 自动跳到 `/v2/#/`；`redeploy.sh` 设 `AI4R_GRADIO_PY` 时会自动做这组检查。线上重新部署后，无登录浏览器打开空间页直接显示工作台首页，深链（如 `#/framework`）也正常。
5. 备选方案（未采用）：改 Static 类型（nginx 直接发文件，但不能开 OAuth、不能放服务器端密钥，且 `/.git/config` 可被访问）；改 Docker 类型（账号已实名，可用，需自写 Dockerfile，端口 7860）。
